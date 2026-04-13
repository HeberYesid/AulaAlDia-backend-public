from django.db import migrations, models


def seed_default_questions(apps, schema_editor):
    TeacherEvaluationQuestion = apps.get_model("courses", "TeacherEvaluationQuestion")
    Tenant = apps.get_model("accounts", "Tenant")

    default_questions = [
        {
            "code": "clarity",
            "prompt": "Claridad al explicar",
            "help_text": "Evalúa qué tan claro fue el docente al explicar los temas.",
            "question_type": "SCALE_1_5",
            "is_required": True,
            "is_active": True,
            "display_order": 1,
        },
        {
            "code": "methodology",
            "prompt": "Metodología",
            "help_text": "Evalúa si la metodología usada facilitó el aprendizaje.",
            "question_type": "SCALE_1_5",
            "is_required": True,
            "is_active": True,
            "display_order": 2,
        },
        {
            "code": "engagement",
            "prompt": "Motivación y acompañamiento",
            "help_text": "Evalúa el nivel de acompañamiento y motivación brindado.",
            "question_type": "SCALE_1_5",
            "is_required": True,
            "is_active": True,
            "display_order": 3,
        },
        {
            "code": "respect",
            "prompt": "Respeto y trato",
            "help_text": "Evalúa el respeto y trato recibido por parte del docente.",
            "question_type": "SCALE_1_5",
            "is_required": True,
            "is_active": True,
            "display_order": 4,
        },
    ]

    for tenant in Tenant.objects.all().iterator():
        for definition in default_questions:
            TeacherEvaluationQuestion.objects.get_or_create(
                tenant=tenant,
                code=definition["code"],
                defaults={
                    "prompt": definition["prompt"],
                    "help_text": definition["help_text"],
                    "question_type": definition["question_type"],
                    "is_required": definition["is_required"],
                    "is_active": definition["is_active"],
                    "display_order": definition["display_order"],
                },
            )


def backfill_evaluation_responses(apps, schema_editor):
    TeacherEvaluation = apps.get_model("courses", "TeacherEvaluation")
    TeacherEvaluationQuestion = apps.get_model("courses", "TeacherEvaluationQuestion")
    TeacherEvaluationExtraResponse = apps.get_model("courses", "TeacherEvaluationExtraResponse")

    code_to_legacy_field = {
        "clarity": "clarity_score",
        "methodology": "methodology_score",
        "engagement": "engagement_score",
        "respect": "respect_score",
    }

    questions_by_tenant_id = {}
    for question in TeacherEvaluationQuestion.objects.filter(
        code__in=code_to_legacy_field.keys()
    ).iterator():
        questions_by_tenant_id.setdefault(question.tenant_id, {})[question.code] = question

    bulk = []
    for evaluation in TeacherEvaluation.objects.all().iterator():
        tenant_questions = questions_by_tenant_id.get(evaluation.tenant_id, {})
        for code, field_name in code_to_legacy_field.items():
            question = tenant_questions.get(code)
            if question is None:
                continue
            score_value = getattr(evaluation, field_name, None)
            if score_value is None:
                continue
            bulk.append(
                TeacherEvaluationExtraResponse(
                    tenant_id=evaluation.tenant_id,
                    evaluation_id=evaluation.id,
                    question_id=question.id,
                    numeric_score=score_value,
                    text_answer="",
                )
            )

    if bulk:
        TeacherEvaluationExtraResponse.objects.bulk_create(
            bulk,
            ignore_conflicts=True,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("courses", "0040_teacherattendanceshift_unique_daily_shift"),
    ]

    operations = [
        migrations.AddField(
            model_name="teacherevaluationquestion",
            name="code",
            field=models.CharField(
                blank=True,
                default="",
                help_text=(
                    "Código interno opcional para preguntas preconfiguradas. "
                    "Las personalizadas pueden dejarlo vacío."
                ),
                max_length=50,
            ),
        ),
        migrations.RunPython(seed_default_questions, migrations.RunPython.noop),
        migrations.RunPython(backfill_evaluation_responses, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="teacherevaluation",
            name="clarity_score",
        ),
        migrations.RemoveField(
            model_name="teacherevaluation",
            name="engagement_score",
        ),
        migrations.RemoveField(
            model_name="teacherevaluation",
            name="methodology_score",
        ),
        migrations.RemoveField(
            model_name="teacherevaluation",
            name="respect_score",
        ),
        migrations.RemoveField(
            model_name="teacherevaluation",
            name="comment",
        ),
        migrations.AddConstraint(
            model_name="teacherevaluationquestion",
            constraint=models.UniqueConstraint(
                condition=~models.Q(code=""),
                fields=("tenant", "code"),
                name="courses_teacher_eval_question_unique_tenant_code",
            ),
        ),
        migrations.AddIndex(
            model_name="teacherevaluationquestion",
            index=models.Index(
                fields=["tenant", "code"],
                name="courses_tea_tenant__96bc0f_idx",
            ),
        ),
    ]
