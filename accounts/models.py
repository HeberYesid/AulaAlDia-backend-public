from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils import timezone
from datetime import timedelta
import secrets
import random
import uuid


class User(AbstractUser):
    class Roles(models.TextChoices):
        ADMIN = "ADMIN", "Administrador"
        TEACHER = "TEACHER", "Profesor"
        TUTOR = "TUTOR", "Acudiente"
        STUDENT = "STUDENT", "Estudiante"

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Roles.choices, default=Roles.STUDENT)
    is_email_verified = models.BooleanField(default=False)
    session_timeout = models.IntegerField(
        default=30,
        help_text="Tiempo de inactividad en minutos antes de cerrar sesión automáticamente (5-120 minutos)",
    )
    last_login_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="Dirección IP de la última sesión iniciada",
    )
    tutor = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Acudiente",
        related_name="students",
        limit_choices_to={"role": "TUTOR"},
        help_text="Acudiente asignado al estudiante",
    )
    tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
        help_text="Institución a la que pertenece el usuario.",
    )
    active_tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="active_users",
        help_text="Institución activa seleccionada por el usuario",
    )
    is_global_admin = models.BooleanField(
        default=False,
        help_text="Administrador global con capacidad de soporte multiinstitución",
    )
    support_access_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Fin de la sesión temporal de soporte global",
    )
    legal_consent_version = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Versión de documentos legales aceptada durante el registro.",
    )
    legal_consent_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Fecha y hora en la que se aceptaron términos y tratamiento de datos.",
    )
    legal_consent_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="IP desde la que se aceptó el consentimiento legal.",
    )
    legal_consent_user_agent = models.CharField(
        max_length=1000,
        blank=True,
        default="",
        help_text="User-Agent reportado al aceptar el consentimiento legal.",
    )

    def clean(self):
        super().clean()

        if self.tenant_id and not self.active_tenant_id:
            self.active_tenant = self.tenant

        if (
            self.tenant_id
            and self.active_tenant_id
            and self.active_tenant_id != self.tenant_id
        ):
            if not (self.is_global_admin and self.has_active_support_access()):
                raise ValidationError(
                    {
                        "active_tenant": (
                            "La institución activa debe coincidir con la institución del usuario."
                        )
                    }
                )

        if not self.tenant_id and self.active_tenant_id:
            if not (self.is_global_admin and self.has_active_support_access()):
                raise ValidationError(
                    {
                        "tenant": "El usuario debe pertenecer a una institución para tener una institución activa."
                    }
                )

    def save(self, *args, **kwargs):
        if self.tenant_id and not self.active_tenant_id:
            self.active_tenant = self.tenant
        elif self.tenant_id and self.active_tenant_id != self.tenant_id:
            if not (self.is_global_admin and self.has_active_support_access()):
                self.active_tenant = self.tenant
        elif not self.tenant_id and self.active_tenant_id:
            if not (self.is_global_admin and self.has_active_support_access()):
                self.active_tenant = None

        super().save(*args, **kwargs)

    def has_active_support_access(self) -> bool:
        if not self.is_global_admin:
            return False
        if self.support_access_expires_at is None:
            return False
        return timezone.now() < self.support_access_expires_at

    def create_email_verification_code(
        self, minutes_valid: int = 15, code_type: str = "EMAIL_VERIFICATION"
    ) -> str:
        """
        Crea un código de verificación de 6 dígitos para el usuario.
        Invalida cualquier código anterior no usado del mismo tipo.
        """
        # Invalidar códigos anteriores no usados del mismo tipo
        EmailVerificationCode.objects.filter(
            user=self, is_used=False, code_type=code_type
        ).update(is_used=True)

        # Generar nuevo código de 6 dígitos
        code = f"{random.randint(100000, 999999)}"
        expiry = timezone.now() + timedelta(minutes=minutes_valid)

        EmailVerificationCode.objects.create(
            user=self, code=code, expires_at=expiry, code_type=code_type
        )
        return code


class EmailVerificationCode(models.Model):
    """
    Modelo para códigos de verificación de 6 dígitos enviados por email
    """

    class CodeType(models.TextChoices):
        EMAIL_VERIFICATION = "EMAIL_VERIFICATION", "Verificación de Email"
        PASSWORD_RESET = "PASSWORD_RESET", "Recuperación de Contraseña"

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="verification_codes"
    )
    code = models.CharField(max_length=6)
    code_type = models.CharField(
        max_length=20, choices=CodeType.choices, default=CodeType.EMAIL_VERIFICATION
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Código de Verificación"
        verbose_name_plural = "Códigos de Verificación"

    def is_valid(self) -> bool:
        return (not self.is_used) and timezone.now() < self.expires_at

    def mark_used(self):
        self.is_used = True
        self.save(update_fields=["is_used"])

    def __str__(self):
        return f"Código {self.code} ({self.get_code_type_display()}) para {self.user.email}"


class Tenant(models.Model):
    """Institución/organización dentro del modelo SaaS."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Activo"
        TRIAL = "TRIAL", "En prueba"
        SUSPENDED = "SUSPENDED", "Suspendido"

    class Plan(models.TextChoices):
        SCHOOL = "SCHOOL", "School"
        ENTERPRISE = "ENTERPRISE", "Enterprise"

    HEX_COLOR_VALIDATOR = RegexValidator(
        regex=r"^#[0-9A-Fa-f]{6}$",
        message="Usa un color HEX válido en formato #RRGGBB.",
    )

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=180)
    display_name = models.CharField(
        max_length=180,
        blank=True,
        default="",
        help_text="Nombre de marca visible en la interfaz.",
    )
    slug = models.SlugField(max_length=120, unique=True)
    sidebar_logo_url = models.URLField(
        blank=True,
        default="",
        help_text="Logo principal mostrado en sidebar y navegación pública.",
    )
    favicon_url = models.URLField(
        blank=True,
        default="",
        help_text="Favicon pequeño para pestañas del navegador.",
    )
    primary_color = models.CharField(
        max_length=7,
        default="#3b82f6",
        validators=[HEX_COLOR_VALIDATOR],
        help_text="Color primario de marca en formato HEX (#RRGGBB).",
    )
    accent_color = models.CharField(
        max_length=7,
        default="#8b5cf6",
        validators=[HEX_COLOR_VALIDATOR],
        help_text="Color acento de marca en formato HEX (#RRGGBB).",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.TRIAL,
    )
    plan = models.CharField(
        max_length=20,
        choices=Plan.choices,
        default=Plan.SCHOOL,
    )
    max_subjects = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=10,
        help_text="Límite de materias por institución (None o <=0 = sin límite)",
    )
    max_students = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=200,
        help_text="Límite de estudiantes activos por institución (None o <=0 = sin límite)",
    )
    max_teachers = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=5,
        help_text="Límite de docentes activos por institución (None o <=0 = sin límite)",
    )
    max_members = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=250,
        help_text="Límite total de miembros activos por institución (None o <=0 = sin límite)",
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_tenants",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "Institución"
        verbose_name_plural = "Instituciones"

    def __str__(self):
        return self.name

    @property
    def effective_display_name(self) -> str:
        value = (self.display_name or "").strip()
        return value or self.name

    @classmethod
    def plan_quota_defaults(cls, plan: str) -> dict[str, int | None]:
        defaults = {
            cls.Plan.SCHOOL: {
                "max_subjects": 80,
                "max_students": 2000,
                "max_teachers": 120,
                "max_members": 2300,
            },
            cls.Plan.ENTERPRISE: {
                "max_subjects": None,
                "max_students": None,
                "max_teachers": None,
                "max_members": None,
            },
        }
        return defaults.get(plan, defaults[cls.Plan.SCHOOL]).copy()

    def apply_plan_defaults(self, plan: str | None = None):
        effective_plan = plan or self.plan
        defaults = self.plan_quota_defaults(effective_plan)
        self.max_subjects = defaults["max_subjects"]
        self.max_students = defaults["max_students"]
        self.max_teachers = defaults["max_teachers"]
        self.max_members = defaults["max_members"]

    @staticmethod
    def _limit_reached(current: int, limit: int | None) -> bool:
        if limit is None or limit <= 0:
            return False
        return current >= limit

    def is_subject_limit_reached(self) -> bool:
        current = self.current_subjects_count()
        return self._limit_reached(current, self.max_subjects)

    def current_subjects_count(self) -> int:
        from courses.models import Subject

        return Subject.objects.filter(tenant=self).count()

    def is_student_limit_reached(self) -> bool:
        current = self.current_students_count()
        return self._limit_reached(current, self.max_students)

    def current_students_count(self) -> int:
        from courses.models import Enrollment

        return (
            Enrollment.objects.filter(tenant=self)
            .values("student_id")
            .distinct()
            .count()
        )

    def is_teacher_limit_reached(self) -> bool:
        current = self.current_teachers_count()
        return self._limit_reached(current, self.max_teachers)

    def current_teachers_count(self) -> int:
        return User.objects.filter(
            tenant=self,
            is_active=True,
            role=User.Roles.TEACHER,
        ).count()

    def is_member_limit_reached(self) -> bool:
        current = self.current_members_count()
        return self._limit_reached(current, self.max_members)

    def current_members_count(self) -> int:
        return User.objects.filter(tenant=self, is_active=True).count()


class TenantAccessAudit(models.Model):
    class Action(models.TextChoices):
        LOGIN = "LOGIN", "Inicio de sesión"
        LOGOUT = "LOGOUT", "Cierre de sesión"

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="tenant_access_audits",
    )
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="access_audits",
    )
    action = models.CharField(max_length=30, choices=Action.choices)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Auditoría de Acceso (Login y Sesiones)"
        verbose_name_plural = "Auditorías de Accesos (Logins y Sesiones)"

    def __str__(self):
        return f"{self.user.email} -> {self.tenant.slug} ({self.action})"


class GlobalSupportAccessAudit(models.Model):
    class Action(models.TextChoices):
        ACTIVATE = "ACTIVATE", "Activar acceso global"
        EXTEND = "EXTEND", "Extender acceso global"
        REVOKE = "REVOKE", "Revocar acceso global"

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="global_support_access_audits",
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    reason = models.CharField(max_length=500)
    previous_expires_at = models.DateTimeField(null=True, blank=True)
    new_expires_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Auditoría de Soporte Técnico (Pase Libre/Superadmin)"
        verbose_name_plural = "Auditorías de Soporte Técnico (Pase Libre/Superadmin)"

    def __str__(self):
        return f"{self.user.email} ({self.action})"


class TenantCommercialAudit(models.Model):
    class Action(models.TextChoices):
        UPDATE = "UPDATE", "Actualizar plan/cuotas"

    actor = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="tenant_commercial_audits",
    )
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="commercial_audits",
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    reason = models.CharField(max_length=500)
    previous_data = models.JSONField(default=dict)
    new_data = models.JSONField(default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Auditoría Comercial (Cambios de Plan y Cuotas)"
        verbose_name_plural = "Auditorías Comerciales (Cambios de Plan y Cuotas)"

    def __str__(self):
        return f"{self.actor.email} -> {self.tenant.slug} ({self.action})"


class TenantOperationAudit(models.Model):
    class Category(models.TextChoices):
        ACADEMIC = "ACADEMIC", "Académico"
        USER_MANAGEMENT = "USER_MANAGEMENT", "Gestión de usuarios"
        ACCESS = "ACCESS", "Accesos y sesiones"
        CONFIGURATION = "CONFIGURATION", "Configuración"
        MESSAGING = "MESSAGING", "Mensajería"
        OTHER = "OTHER", "Otro"

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tenant_operation_audits",
    )
    actor_email = models.EmailField(blank=True, default="")
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="operation_audits",
    )
    category = models.CharField(max_length=30, choices=Category.choices)
    action = models.CharField(max_length=100)
    summary = models.CharField(max_length=255)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=255)
    view_name = models.CharField(max_length=120, blank=True, default="")
    target_type = models.CharField(max_length=80, blank=True, default="")
    target_id = models.CharField(max_length=80, blank=True, default="")
    status_code = models.PositiveSmallIntegerField()
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "created_at"]),
            models.Index(fields=["category", "created_at"]),
            models.Index(fields=["action", "created_at"]),
        ]
        verbose_name = "Auditoría de Actividad (Operaciones de Usuarios)"
        verbose_name_plural = "Auditorías de Actividad (Operaciones de Usuarios)"

    def __str__(self):
        return f"{self.tenant.slug} :: {self.action} :: {self.actor_email or 'sistema'}"


class TeacherInvitationCode(models.Model):
    """
    Código de invitación para registro de profesores.
    Solo el admin puede crear estos códigos.
    """

    email = models.EmailField(unique=True, help_text="Email del profesor a invitar")
    code = models.CharField(
        max_length=12, unique=True, help_text="Código de invitación"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="created_invitations"
    )
    tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="teacher_invitation_codes",
    )
    expires_at = models.DateTimeField(help_text="Fecha de expiración")
    used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="used_invitation",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Código de Invitación de Profesor"
        verbose_name_plural = "Códigos de Invitación de Profesores"

    def is_valid(self) -> bool:
        """Verifica si el código es válido (no usado y no expirado)"""
        return (not self.used) and timezone.now() < self.expires_at

    def mark_used(self, user):
        """Marca el código como usado"""
        self.used = True
        self.used_at = timezone.now()
        self.used_by = user
        self.save(update_fields=["used", "used_at", "used_by"])

    @staticmethod
    def generate_code() -> str:
        """Genera un código único de invitación"""
        return secrets.token_urlsafe(9)[:12].upper()

    def __str__(self):
        status = "Usado" if self.used else "Disponible"
        return f"{self.email} - {self.code} ({status})"


class TutorInvitationCode(models.Model):
    """
    Código de invitación para registro de acudientes observadores.
    Solo el admin puede crear estos códigos.
    """

    email = models.EmailField(help_text="Email del acudiente a invitar")
    code = models.CharField(
        max_length=12, unique=True, help_text="Código de invitación"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_tutor_invitations",
    )
    tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tutor_invitation_codes",
    )
    student = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="tutor_invitation_codes",
        limit_choices_to={"role": User.Roles.STUDENT},
        help_text="Estudiante al que quedará vinculado el acudiente al aceptar.",
    )
    expires_at = models.DateTimeField(help_text="Fecha de expiración")
    used = models.BooleanField(default=False)
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="used_tutor_invitation",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Código de Invitación de Acudiente"
        verbose_name_plural = "Códigos de Invitación de Acudientes"
        constraints = [
            models.UniqueConstraint(
                fields=["student"],
                condition=Q(used=False),
                name="unique_pending_tutor_invitation_per_student",
            )
        ]

    def is_valid(self) -> bool:
        """Verifica si el código es válido (no usado y no expirado)"""
        return (not self.used) and timezone.now() < self.expires_at

    def mark_used(self, user):
        """Marca el código como usado"""
        self.used = True
        self.used_at = timezone.now()
        self.used_by = user
        self.save(update_fields=["used", "used_at", "used_by"])

    @staticmethod
    def generate_code() -> str:
        """Genera un código único de invitación"""
        return secrets.token_urlsafe(9)[:12].upper()

    def __str__(self):
        status = "Usado" if self.used else "Disponible"
        return f"{self.email} - {self.code} ({status})"


class ContactMessage(models.Model):
    """
    Modelo para almacenar mensajes de contacto del formulario público
    """

    class Subject(models.TextChoices):
        SOPORTE = "soporte", "Soporte Técnico"
        REGISTRO = "registro", "Problema con Registro"
        CALIFICACIONES = "calificaciones", "Consulta sobre Calificaciones"
        PROFESOR = "profesor", "Solicitud de Acceso como Profesor"
        HABEAS_DATA = "habeas_data", "Solicitud de Habeas Data / Revocatoria"
        BUG = "bug", "Reportar un Error"
        SUGERENCIA = "sugerencia", "Sugerencia o Mejora"
        OTRO = "otro", "Otro"

    name = models.CharField(max_length=200, help_text="Nombre completo del remitente")
    email = models.EmailField(help_text="Email de contacto")
    subject = models.CharField(
        max_length=50, choices=Subject.choices, help_text="Asunto del mensaje"
    )
    message = models.TextField(help_text="Contenido del mensaje")
    legal_consent_accepted = models.BooleanField(
        default=False,
        help_text="Confirma si el remitente autorizó el tratamiento de datos.",
    )
    legal_consent_version = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Versión de documentos legales aceptada en el formulario de contacto.",
    )
    legal_consent_accepted_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Fecha y hora de la aceptación legal en el formulario de contacto.",
    )
    legal_consent_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="IP desde la que se envió el consentimiento legal del formulario.",
    )
    legal_consent_user_agent = models.CharField(
        max_length=1000,
        blank=True,
        default="",
        help_text="User-Agent reportado al enviar el consentimiento legal del formulario.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(
        default=False, help_text="Marca si el mensaje fue leído"
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Mensaje de Contacto"
        verbose_name_plural = "Mensajes de Contacto"

    def __str__(self):
        return f"{self.name} - {self.get_subject_display()} ({self.created_at.strftime('%Y-%m-%d')})"


class WaitlistEntry(models.Model):
    """Registro de interesados en la waitlist pública de la landing."""

    name = models.CharField(max_length=120, help_text="Nombre de la persona interesada")
    email = models.EmailField(
        unique=True,
        help_text="Correo único para seguimiento de la waitlist.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["created_at"])]
        verbose_name = "Registro de Waitlist"
        verbose_name_plural = "Registros de Waitlist"

    def __str__(self):
        return f"{self.email} ({self.created_at.strftime('%Y-%m-%d')})"


class SupportTicket(models.Model):
    """Ticket de atención al cliente creado por administradores institucionales."""

    class Status(models.TextChoices):
        OPEN = "OPEN", "Abierto"
        IN_REVIEW = "IN_REVIEW", "En revisión"
        RESOLVED = "RESOLVED", "Resuelto"

    tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.CASCADE,
        related_name="support_tickets",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_support_tickets",
    )
    created_by_email = models.EmailField(blank=True, default="")
    subject = models.CharField(max_length=180)
    message = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "created_at"]),
            models.Index(fields=["tenant", "status", "created_at"]),
        ]
        verbose_name = "Ticket de Atención al Cliente"
        verbose_name_plural = "Tickets de Atención al Cliente"

    def save(self, *args, **kwargs):
        if self.status == self.Status.RESOLVED and self.resolved_at is None:
            self.resolved_at = timezone.now()
        elif self.status != self.Status.RESOLVED and self.resolved_at is not None:
            self.resolved_at = None

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.tenant.slug} :: Ticket #{self.id} :: {self.subject}"
