from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('advanced_report_builder', '0035_dashboard_get_latest_by'),
    ]

    operations = [
        migrations.AddField(
            model_name='dashboard',
            name='theme',
            field=models.PositiveSmallIntegerField(choices=[(1, 'Classic'), (2, 'Modern')], default=1),
        ),
    ]
