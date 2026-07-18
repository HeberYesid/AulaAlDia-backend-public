from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import date

from accounts.models import Tenant, User
from courses.models import (
    AcademicPeriod,
    Enrollment,
    SchoolYear,
    Subject,
)
from courses.models_curriculum import Course, CourseSection, GradeLevel
from messaging.models import Conversation, Message
from notifications.models import Notification


DEMO_TENANT_SLUG = "demo"
DEMO_PASSWORD = "[REMOVED-DEMO-PASSWORD]"

SUBJECTS = [
    {"name": "Matematicas", "code": "MAT-001"},
    {"name": "Lengua Espanola", "code": "ESP-002"},
    {"name": "Ciencias Naturales", "code": "CIE-003"},
    {"name": "Ingles", "code": "ING-004"},
    {"name": "Ciencias Sociales", "code": "SOC-005"},
    {"name": "Informatica", "code": "INF-006"},
]

USERS = [
    {"email": "admin@demo.com", "role": User.Roles.ADMIN, "first_name": "Carlos"},
    {"email": "profesor@demo.com", "role": User.Roles.TEACHER, "first_name": "Maria"},
    {"email": "estudiante@demo.com", "role": User.Roles.STUDENT, "first_name": "Juan"},
    {"email": "tutor@demo.com", "role": User.Roles.TUTOR, "first_name": "Pedro"},
]


class Command(BaseCommand):
    help = "Seed demo data for the AulaAlDia platform."

    def handle(self, *args, **options):
        tenant = self._ensure_tenant()
        users = self._ensure_users(tenant)
        admin, teacher, student, tutor = (
            users["admin@demo.com"],
            users["profesor@demo.com"],
            users["estudiante@demo.com"],
            users["tutor@demo.com"],
        )

        school_year = self._ensure_school_year(tenant, teacher)
        period = self._ensure_academic_period(tenant, teacher)
        course = self._ensure_course(tenant, school_year)
        subjects = self._ensure_subjects(tenant, teacher, course)
        self._ensure_enrollments(tenant, student, subjects)
        self._ensure_notifications(student, teacher, admin)
        self._ensure_conversation(tenant, student, teacher)

        self.stdout.write(self.style.SUCCESS("Demo seed completed."))
        self.stdout.write(f"  Admin:    admin@demo.com / {DEMO_PASSWORD}")
        self.stdout.write(f"  Profesor: profesor@demo.com / {DEMO_PASSWORD}")
        self.stdout.write(f"  Estudiante: estudiante@demo.com / {DEMO_PASSWORD}")
        self.stdout.write(f"  Tutor:    tutor@demo.com / {DEMO_PASSWORD}")

    def _ensure_tenant(self):
        tenant, created = Tenant.objects.get_or_create(
            slug=DEMO_TENANT_SLUG,
            defaults={
                "name": "Colegio Demo AulaAlDia",
                "status": Tenant.Status.TRIAL,
                "plan": Tenant.Plan.SCHOOL,
                "max_subjects": 20,
                "max_students": 500,
                "max_teachers": 50,
                "max_members": 600,
            },
        )
        if created:
            self.stdout.write(f"Created tenant: {tenant.name}")
        else:
            self.stdout.write(f"Tenant already exists: {tenant.name}")
        return tenant

    def _ensure_users(self, tenant):
        users = {}
        for user_data in USERS:
            email = user_data["email"]
            user, created = User.objects.get_or_create(
                email=email,
                defaults={
                    "username": email,
                    "role": user_data["role"],
                    "tenant": tenant,
                    "active_tenant": tenant,
                    "first_name": user_data["first_name"],
                    "last_name": "Demo",
                    "is_email_verified": True,
                    "is_active": True,
                },
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save(update_fields=["password"])
                self.stdout.write(f"Created user: {email}")
            else:
                if user.tenant_id != tenant.id:
                    user.tenant = tenant
                if user.active_tenant_id != tenant.id:
                    user.active_tenant = tenant
                if not user.is_email_verified:
                    user.is_email_verified = True
                if not user.is_active:
                    user.is_active = True
                user.set_password(DEMO_PASSWORD)
                user.save()
                self.stdout.write(f"Updated user: {email}")
            users[email] = user
        return users

    def _ensure_school_year(self, tenant, created_by):
        today = timezone.localdate()
        start = date(today.year, 1, 1)
        end = date(today.year, 12, 31)

        school_year, created = SchoolYear.objects.get_or_create(
            tenant=tenant,
            start_date=start,
            end_date=end,
            defaults={
                "enrollment_open_date": start,
                "enrollment_close_date": end,
                "is_active": False,
                "created_by": created_by,
            },
        )

        SchoolYear.objects.filter(tenant=tenant, is_active=True).exclude(pk=school_year.pk).update(
            is_active=False
        )

        school_year.enrollment_open_date = start
        school_year.enrollment_close_date = end
        school_year.created_by = created_by
        school_year.is_active = True
        school_year.save()

        if created:
            self.stdout.write(f"Created school year: {school_year.label}")
        else:
            self.stdout.write(f"School year already exists: {school_year.label}")
        return school_year

    def _ensure_academic_period(self, tenant, created_by):
        today = timezone.localdate()
        period, created = AcademicPeriod.objects.get_or_create(
            tenant=tenant,
            year=today.year,
            sequence=1,
            defaults={
                "name": "Periodo 1",
                "start_date": date(today.year, 1, 1),
                "end_date": date(today.year, 12, 31),
                "is_closed": False,
                "created_by": created_by,
            },
        )
        if period.is_closed:
            period.is_closed = False
            period.save()
        if created:
            self.stdout.write("Created academic period: Periodo 1")
        else:
            self.stdout.write("Academic period already exists")
        return period

    def _ensure_course(self, tenant, school_year):
        grade_level, _ = GradeLevel.objects.get_or_create(
            tenant=tenant,
            name="Decimo",
            defaults={"order": 10, "is_active": True},
        )

        section, _ = CourseSection.objects.get_or_create(
            tenant=tenant,
            name="A",
            defaults={"is_active": True},
        )

        course, created = Course.objects.get_or_create(
            tenant=tenant,
            grade_level=grade_level,
            section=section,
            school_year=school_year,
            defaults={
                "display_name": "10-A",
                "is_active": True,
            },
        )
        if created:
            self.stdout.write(f"Created course: {course.display_name}")
        else:
            self.stdout.write(f"Course already exists: {course.display_name}")
        return course

    def _ensure_subjects(self, tenant, teacher, course):
        subjects = []
        for subj_data in SUBJECTS:
            subject, created = Subject.objects.get_or_create(
                tenant=tenant,
                code=subj_data["code"],
                defaults={
                    "name": subj_data["name"],
                    "course": course,
                    "teacher": teacher,
                },
            )
            if created:
                self.stdout.write(f"Created subject: {subject.name}")
            else:
                subject.name = subj_data["name"]
                subject.course = course
                subject.teacher = teacher
                subject.save()
                self.stdout.write(f"Updated subject: {subject.name}")
            subjects.append(subject)
        return subjects

    def _ensure_enrollments(self, tenant, student, subjects):
        for subject in subjects:
            _, created = Enrollment.objects.get_or_create(
                tenant=tenant,
                subject=subject,
                student=student,
            )
            if created:
                self.stdout.write(f"Enrolled student in: {subject.name}")

    def _ensure_notifications(self, student, teacher, admin):
        if not Notification.objects.filter(recipient=student).exists():
            Notification.objects.bulk_create(
                [
                    Notification(
                        recipient=student,
                        type=Notification.Type.GENERAL,
                        title="Bienvenido a AulaAlDia",
                        message="Este es tu panel de estudiante. Aqui podras ver tus materias, notas y asistencia.",
                        is_read=False,
                        link_url="/dashboard",
                    ),
                    Notification(
                        recipient=student,
                        type=Notification.Type.ENROLLMENT_CREATED,
                        title="Inscripcion confirmada",
                        message="Has sido inscrito en 6 materias para el periodo actual.",
                        is_read=True,
                        link_url="/my-subjects",
                    ),
                    Notification(
                        recipient=student,
                        type=Notification.Type.RESULTS_UPDATED,
                        title="Nuevas calificaciones",
                        message="Tus notas de Matematicas han sido actualizadas.",
                        is_read=False,
                        link_url="/my-results",
                    ),
                ]
            )
            self.stdout.write("Created student notifications")

        if not Notification.objects.filter(recipient=teacher).exists():
            Notification.objects.bulk_create(
                [
                    Notification(
                        recipient=teacher,
                        type=Notification.Type.GENERAL,
                        title="Bienvenida a AulaAlDia",
                        message="Este es tu panel de profesor. Desde aqui puedes gestionar materias, calificaciones y asistencia.",
                        is_read=False,
                        link_url="/dashboard",
                    ),
                    Notification(
                        recipient=teacher,
                        type=Notification.Type.GENERAL,
                        title="Periodo activo",
                        message="El Periodo 1 esta abierto. Recuerda registrar las notas antes de la fecha limite.",
                        is_read=True,
                        link_url="/subjects",
                    ),
                ]
            )
            self.stdout.write("Created teacher notifications")

        if not Notification.objects.filter(recipient=admin).exists():
            Notification.objects.bulk_create(
                [
                    Notification(
                        recipient=admin,
                        type=Notification.Type.GENERAL,
                        title="Bienvenido a AulaAlDia",
                        message="Este es tu panel de administrador. Gestiona usuarios, materias y la configuracion de la institucion.",
                        is_read=False,
                        link_url="/admin-dashboard",
                    ),
                ]
            )
            self.stdout.write("Created admin notifications")

    def _ensure_conversation(self, tenant, student, teacher):
        if (
            Conversation.objects.filter(tenant=tenant, participants=student)
            .filter(participants=teacher)
            .exists()
        ):
            self.stdout.write("Conversation already exists")
            return

        conversation = Conversation.objects.create(tenant=tenant)
        conversation.participants.add(student, teacher)

        Message.objects.bulk_create(
            [
                Message(
                    conversation=conversation,
                    sender=student,
                    content="Hola profe, tengo una duda sobre la tarea de Matematicas.",
                    is_read=True,
                ),
                Message(
                    conversation=conversation,
                    sender=teacher,
                    content="Claro Juan, dime cual es tu duda y te ayudo.",
                    is_read=True,
                ),
                Message(
                    conversation=conversation,
                    sender=student,
                    content="No entiendo el ejercicio 5 de la guia. Podria explicarlo en clase?",
                    is_read=False,
                ),
            ]
        )
        self.stdout.write("Created demo conversation")
