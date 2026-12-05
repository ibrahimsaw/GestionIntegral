from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('inventory', '0044_maintenance_nature'),
    ]

    operations = [
        migrations.AddField(
            model_name='maintenancepurchaseorder',
            name='cancelled_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
