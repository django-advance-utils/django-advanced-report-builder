import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('advanced_report_builder', '0036_dashboard_theme'),
    ]

    operations = [
        migrations.AddField(
            model_name='dashboard',
            name='single_value_size',
            field=models.PositiveSmallIntegerField(
                default=100,
                help_text="The size of single values' numbers and titles. 100 is the normal size.",
                validators=[
                    django.core.validators.MinValueValidator(25),
                    django.core.validators.MaxValueValidator(300),
                ],
                verbose_name='Single value size (%)',
            ),
        ),
    ]
