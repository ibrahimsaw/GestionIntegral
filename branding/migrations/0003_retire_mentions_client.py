from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('branding', '0002_simplification')]
    operations = [migrations.RemoveField(model_name='brandingdevis', name='mentions_client')]
