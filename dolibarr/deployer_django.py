"""Sur le serveur Linux : python3 /root/deployer_django.py [--appliquer]."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time

ROOT = Path("/projets/GestionIntegral/GestionIntegral")
TARGET = "1b33d2663ba0eee85fd393235414a002e79d3f5a"
BASE = "0e104c4922e529ced5e1ead4cb2f721eba5758ec"
APP = "gestion_integral_app"
COMPOSE = ["docker", "compose", "-p", "gestionintegral", "-f", "docker-compose.yml"]


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def run(*args):
    subprocess.run(args, check=True)


def verify(condition, message):
    if not condition:
        raise SystemExit("Arrêt : " + message)


def backup(db, dest):
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect(dest) as dst:
        src.backup(dst)
        verify(dst.execute("PRAGMA quick_check").fetchall() == [("ok",)], "sauvegarde SQLite invalide")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appliquer", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    os.chdir(ROOT)
    labels = json.loads(output("docker", "inspect", "-f", "{{json .Config.Labels}}", APP))
    for field, expected in [("project", "gestionintegral"), ("service", "web"),
                            ("project.working_dir", str(ROOT)),
                            ("project.config_files", str(ROOT / "docker-compose.yml"))]:
        verify(labels.get("com.docker.compose." + field) == expected, "configuration Compose inattendue : " + field)
    head = output("git", "rev-parse", "HEAD")
    print("Branche et version :", output("git", "branch", "--show-current"), head)
    verify(head in (BASE, TARGET), "version différente, examiner git log -3 --oneline")
    verify(not output("git", "status", "--porcelain", "--untracked-files=no"), "fichiers suivis modifiés")
    verify(Path(".env").is_file(), ".env absent")
    db = ROOT / "data/db.sqlite3"
    verify(db.is_file() and not db.is_symlink(), "base SQLite attendue absente")
    check_db = "from django.conf import settings; print(settings.DATABASES['default']['NAME'])"
    verify(output("docker", "exec", APP, "python", "manage.py", "shell", "-c", check_db).splitlines()[-1]
           == "/app/data/db.sqlite3", "autre base en service")
    verify(output(*COMPOSE, "ps", "-q", "web") == output("docker", "inspect", "-f", "{{.Id}}", APP),
           "service web différent")
    image = output("docker", "inspect", "-f", "{{.Config.Image}}", APP)
    verify(image == "gestionintegral-web", "image différente")
    print("Projet, service, image et chemin SQLite vérifiés.", flush=True)
    if not args.appliquer:
        print("Diagnostic terminé, aucun changement. Utiliser --appliquer pour déployer.")
        return

    run("git", "fetch", "origin", "refs/heads/integration-dolibarr:refs/remotes/origin/integration-dolibarr")
    verify(output("git", "rev-parse", "FETCH_HEAD") == TARGET, "la branche distante a changé")
    folder = Path(tempfile.mkdtemp(prefix="gi-avant-dolibarr-", dir="/root"))
    print("Sauvegardes privées :", folder, flush=True)
    shutil.copyfile(".env", folder / ".env")
    old_image = output("docker", "inspect", "-f", "{{.Image}}", APP)
    run("docker", "tag", old_image, image + ":" + folder.name)
    backup(db, folder / "avant.sqlite3")
    # Construire depuis Git uniquement, sans embarquer .env, les médias ni la base.
    candidate = image + ":dolibarr-" + TARGET[:7]
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", "--format=tar", TARGET], stdout=archive, check=True)
        archive.seek(0)
        subprocess.run(["docker", "build", "-t", candidate, "-"], stdin=archive, check=True)

    test = ["docker", "run", "--rm", "--env-file", ".env", "-e", "DEBUG=False",
            "-e", "DATABASE_PATH=/app/data/test.sqlite3", "-v", str(folder / "test") + ":/app/data",
            candidate, "python", "manage.py"]
    (folder / "test").mkdir()
    shutil.copyfile(folder / "avant.sqlite3", folder / "test/test.sqlite3")
    plan = """from django.db import connection
from django.db.migrations.executor import MigrationExecutor
e = MigrationExecutor(connection)
p = [(m.app_label,m.name,back) for m,back in e.migration_plan(e.loader.graph.leaf_nodes())]
print('Plan', p)
if any(a!='integrations' or n not in ('0001_initial','0002_annuaire') or back for a,n,back in p):
    raise SystemExit('Migration inattendue')
"""
    run(*test, "shell", "-c", plan)
    run(*test, "migrate", "--noinput")
    run(*test, "check")
    run(*test, "migrate", "--check")
    if head != TARGET:
        if "integration-dolibarr" in output("git", "branch", "--format=%(refname:short)").splitlines():
            run("git", "merge-base", "--is-ancestor", "integration-dolibarr", TARGET)
        run("git", "switch", "integration-dolibarr")
        run("git", "merge", "--ff-only", TARGET)
    verify(output("git", "rev-parse", "HEAD") == TARGET, "version de travail différente")
    run(*COMPOSE, "stop", "web")
    try:
        backup(db, folder / "final.sqlite3")
        run("docker", "tag", candidate, image)
        run(*COMPOSE, "up", "-d", "--no-build", "--no-deps", "--force-recreate", "web")
        for _ in range(60):
            probe = subprocess.run(["docker", "exec", APP, "python", "-c",
                                    "import socket; socket.create_connection(('127.0.0.1',8000),2).close()"],
                                   stderr=subprocess.DEVNULL)
            if probe.returncode == 0:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Django ne répond pas sur le port 8000")
        run(*COMPOSE, "restart", "gateway")
        run(*COMPOSE, "exec", "-T", "web", "python", "manage.py", "showmigrations", "integrations")
        run(*COMPOSE, "exec", "-T", "web", "python", "manage.py", "migrate", "--check")
        run(*COMPOSE, "exec", "-T", "web", "python", "manage.py", "check")
    except BaseException:
        print("Remise en service de l’ancienne image. Aucune restauration destructive de la base.", flush=True)
        run("docker", "tag", old_image, image)
        run(*COMPOSE, "up", "-d", "--no-build", "--no-deps", "--force-recreate", "web")
        run(*COMPOSE, "restart", "gateway")
        raise
    print("Contrôles Django réussis. Vérifier la configuration Dolibarr et synchroniser l’annuaire.")


if __name__ == "__main__":
    main()
