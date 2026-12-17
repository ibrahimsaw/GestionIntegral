"""Client REST exclusivement en lecture. Aucun secret dans les URL ou exceptions."""
import hashlib
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import requests
from django.conf import settings


class DolibarrError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    base_url: str
    key: str = field(repr=False)
    instance: str = "integral"

    @property
    def source(self):
        return hashlib.sha256(f"{self.base_url}|{self.instance}".encode()).hexdigest()


def configuration():
    if not settings.DOLIBARR_ENABLED:
        raise DolibarrError("L’intégration Dolibarr est désactivée.")
    url = settings.DOLIBARR_URL.strip().rstrip("/")
    key = settings.DOLIBARR_API_KEY.strip()
    instance = settings.DOLIBARR_INSTANCE.strip()
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme == "https" and parts.hostname and not parts.username
            and not parts.password and not parts.query and not parts.fragment
            and not any(c.isspace() for c in url)
            and not parts.path.endswith("/api/index.php")
            and parts.port in (None, 443)
        )
    except ValueError:
        valid = False
    if not valid or not key or not instance or any(c.isspace() for c in key):
        raise DolibarrError("Vérifiez DOLIBARR_URL (HTTPS), DOLIBARR_API_KEY et DOLIBARR_INSTANCE dans .env.")
    url = urlunsplit(("https", parts.hostname.lower(), parts.path.rstrip("/"), "", ""))
    return Config(url, key, instance)


def positive_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise DolibarrError("Identifiant de tiers invalide.")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        raise DolibarrError("Identifiant de tiers invalide.") from None
    if not 0 < result <= 2**63 - 1:
        raise DolibarrError("Identifiant de tiers invalide.")
    return result


def _text(obj, key):
    v = obj.get(key)
    return v.strip() if isinstance(v, str) else ""


@dataclass(frozen=True)
class Tiers:
    id: int
    nom: str
    code: str
    email: str
    telephone: str
    adresse: str
    statut: str

    @classmethod
    def from_json(cls, obj, *, fournisseur=False):
        if not isinstance(obj, dict):
            raise DolibarrError("Réponse tiers invalide.")
        if fournisseur and str(obj.get("fournisseur")) != "1":
            raise DolibarrError("Ce tiers n’est pas un fournisseur Dolibarr.")
        if not fournisseur and str(obj.get("client")) not in ("1", "3"):
            raise DolibarrError("Ce tiers n’est pas un client Dolibarr.")
        nom = _text(obj, "name") or _text(obj, "nom")
        if not nom:
            raise DolibarrError("Un tiers Dolibarr ne possède pas de nom exploitable.")
        adresse = "\n".join(filter(None, [
            _text(obj, "address"),
            " ".join(filter(None, [_text(obj, "zip"), _text(obj, "town")])),
        ]))
        statut = str(obj.get("status", obj.get("statut", "")))
        return cls(positive_id(obj.get("id")), nom, _text(obj, "code_fournisseur" if fournisseur else "code_client"),
                   _text(obj, "email"), _text(obj, "phone"), adresse, statut)

    @property
    def actif(self):
        return self.statut == "1"


class DolibarrAPI:
    PAGE_SIZE = 50

    def __init__(self, config=None):
        self.config = config or configuration()

    def _get(self, endpoint, params=None, empty_list=False):
        try:
            response = requests.get(
                self.config.base_url + "/api/index.php/" + endpoint,
                headers={"DOLAPIKEY": self.config.key, "Accept": "application/json"},
                params=params, timeout=(5, 15), allow_redirects=False, verify=True,
            )
        except requests.RequestException:
            raise DolibarrError("Connexion à Dolibarr impossible (réseau, délai ou certificat TLS).") from None
        if response.status_code in (401, 403):
            raise DolibarrError("Accès refusé : vérifiez la clé API et les droits sur les tiers.")
        if empty_list and response.status_code == 404:
            try:
                message = response.json().get("error", {}).get("message", "").lower()
            except (ValueError, AttributeError):
                message = ""
            if message.strip().rstrip(".") in {"no thirdparty found", "no third party found", "no thirdparties found"}:
                return []
        if response.status_code != 200:
            raise DolibarrError(f"Dolibarr a répondu HTTP {response.status_code}. Vérifiez l’API et le tiers demandé.")
        try:
            return response.json()
        except ValueError:
            raise DolibarrError("Réponse Dolibarr non JSON.") from None

    def clients(self, page=0, sort=None, direction=None):
        params = {
            "mode": 1, "limit": self.PAGE_SIZE, "page": page,
        }
        sort_fields = {"id": "t.rowid", "nom": "t.nom"}
        if sort is not None:
            if sort not in sort_fields or direction not in ("asc", "desc"):
                raise DolibarrError("Critère de tri des clients invalide.")
            params["sortfield"] = sort_fields[sort]
            params["sortorder"] = direction.upper()
        data = self._get("thirdparties", params=params, empty_list=True)
        if not isinstance(data, list) or len(data) > self.PAGE_SIZE:
            raise DolibarrError("Format de liste Dolibarr inattendu.")
        clients = [Tiers.from_json(obj) for obj in data]
        if len({t.id for t in clients}) != len(clients):
            raise DolibarrError("Dolibarr a retourné des identifiants en double.")
        return clients

    def client(self, remote_id):
        remote_id = positive_id(remote_id)
        tiers = Tiers.from_json(self._get(f"thirdparties/{remote_id}"))
        if tiers.id != remote_id:
            raise DolibarrError("L’identifiant retourné ne correspond pas au tiers demandé.")
        return tiers
