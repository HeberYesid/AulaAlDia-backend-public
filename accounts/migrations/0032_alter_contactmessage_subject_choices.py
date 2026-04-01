from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0031_waitlistentry"),
    ]

    operations = [
        migrations.AlterField(
            model_name="contactmessage",
            name="subject",
            field=models.CharField(
                choices=[
                    ("soporte", "Soporte Técnico"),
                    ("registro", "Problema con Registro"),
                    ("calificaciones", "Consulta sobre Calificaciones"),
                    ("profesor", "Solicitud de Acceso como Profesor"),
                    (
                        "habeas_data",
                        "Solicitud de Habeas Data / Revocatoria",
                    ),
                    ("bug", "Reportar un Error"),
                    ("sugerencia", "Sugerencia o Mejora"),
                    ("otro", "Otro"),
                ],
                help_text="Asunto del mensaje",
                max_length=50,
            ),
        ),
    ]