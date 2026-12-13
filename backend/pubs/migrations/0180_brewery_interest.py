from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pubs', '0179_wrapped_rank'),
    ]

    operations = [
        migrations.CreateModel(
            name='BreweryInterest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('brewery', models.CharField(max_length=150, verbose_name='Pivovar')),
                ('name', models.CharField(max_length=150, verbose_name='Jméno')),
                ('email', models.EmailField(max_length=254, unique=True, verbose_name='E-mail')),
                ('note', models.TextField(blank=True, max_length=1000, verbose_name='Poznámka')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Odesláno')),
            ],
            options={
                'verbose_name': 'Zájemce o report čepu',
                'verbose_name_plural': 'Zájemci o report čepu',
            },
        ),
        migrations.AlterField(
            model_name='webstatsdaily',
            name='metric',
            field=models.CharField(choices=[('view', 'Zobrazení stránky'), ('store_ios', 'Klik na App Store'), ('store_android', 'Klik na Google Play'), ('brewery_interest', 'Zájem o report čepu')], max_length=16, verbose_name='Metrika'),
        ),
    ]
