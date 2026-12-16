from django.core.management.base import BaseCommand, CommandError
from integrations.api import DolibarrAPI, DolibarrError


class Command(BaseCommand):
    help = "Teste la lecture de la première page des clients Dolibarr, sans écriture."

    def handle(self, *args, **options):
        try:
            rows = DolibarrAPI().clients()
        except DolibarrError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(f"API accessible : {len(rows)} client(s) sur la première page."))
