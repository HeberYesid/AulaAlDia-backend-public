from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django import forms
from django.utils.translation import gettext_lazy as _
from django.utils import timezone
from datetime import timedelta
from .models import (
    User,
    EmailVerificationCode,
    TeacherInvitationCode,
    TutorInvitationCode,
    ContactMessage,
    WaitlistEntry,
    SupportTicket,
    Tenant,
    TenantAccessAudit,
    GlobalSupportAccessAudit,
    TenantCommercialAudit,
    TenantOperationAudit,
)
from .utils import send_teacher_invitation_email, send_tutor_invitation_email
from .tenant_context import resolve_active_tenant, is_active_tenant
from django.contrib.auth.models import Group

# Ocultar el modelo Group del admin ya que no se usa en este proyecto
try:
    admin.site.unregister(Group)
except admin.sites.NotRegistered:
    pass

# Personalizar títulos del admin
admin.site.site_header = "AulaAlDía - Panel de Administración"
admin.site.site_title = "AulaAlDía Admin"
admin.site.index_title = "Gestión del Sistema"


def _validate_user_admin_tenant(cleaned_data):
    tenant = cleaned_data.get("tenant")
    active_tenant = cleaned_data.get("active_tenant")

    if tenant is None:
        raise forms.ValidationError(
            {"tenant": "Debes asignar una institución activa al usuario."}
        )

    if not is_active_tenant(tenant):
        raise forms.ValidationError(
            {"tenant": "Solo puedes asignar instituciones activas al usuario."}
        )

    if active_tenant and not is_active_tenant(active_tenant):
        raise forms.ValidationError(
            {
                "active_tenant": (
                    "La institución activa del usuario debe ser una institución activa."
                )
            }
        )

    if active_tenant and active_tenant != tenant:
        raise forms.ValidationError(
            {
                "active_tenant": (
                    "La institución activa debe coincidir con la institución del usuario."
                )
            }
        )

    cleaned_data["active_tenant"] = tenant
    return cleaned_data


class UserAdminForm(UserChangeForm):
    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tenant"].queryset = Tenant.objects.exclude(
            status=Tenant.Status.SUSPENDED
        )
        self.fields["active_tenant"].queryset = Tenant.objects.exclude(
            status=Tenant.Status.SUSPENDED
        )

    def clean(self):
        cleaned_data = super().clean()
        return _validate_user_admin_tenant(cleaned_data)

    def save(self, commit=True):
        user = super().save(commit=False)
        user.active_tenant = user.tenant
        if commit:
            user.save()
            self.save_m2m()
        return user


class UserAdminCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = (
            "username",
            "email",
            "role",
            "tenant",
            "tutor",
            "is_email_verified",
            "is_global_admin",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tenant"].queryset = Tenant.objects.exclude(
            status=Tenant.Status.SUSPENDED
        )

    def clean(self):
        cleaned_data = super().clean()
        return _validate_user_admin_tenant(cleaned_data)

    def save(self, commit=True):
        user = super().save(commit=False)
        user.active_tenant = user.tenant
        if commit:
            user.save()
            self.save_m2m()
        return user


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Gestión de usuarios del sistema (Estudiantes, Profesores, Acudientes, Administradores)"""

    form = UserAdminForm
    add_form = UserAdminCreationForm

    # Show extra fields in change form
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (_("Información Personal"), {"fields": ("first_name", "last_name", "email")}),
        (_("Permisos y Acceso"), {"fields": ("is_active", "is_staff", "is_superuser")}),
        (_("Fechas Importantes"), {"fields": ("last_login", "date_joined")}),
        (
            _("AulaAlDía - Configuración"),
            {
                "fields": (
                    "role",
                    "tenant",
                    "active_tenant",
                    "is_email_verified",
                    "is_global_admin",
                    "support_access_expires_at",
                )
            },
        ),
        (_("Vínculo Académico"), {"fields": ("tutor",)}),
    )

    # Show extra fields in add form and use password1/password2 flow
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "password1",
                    "password2",
                    "role",
                    "tenant",
                    "tutor",
                    "is_email_verified",
                    "is_global_admin",
                ),
            },
        ),
    )

    list_display = (
        "id",
        "username",
        "email",
        "role",
        "tenant",
        "active_tenant",
        "tutor",
        "is_email_verified",
        "is_global_admin",
        "is_staff",
        "is_active",
    )
    list_filter = (
        "role",
        "tenant",
        "is_email_verified",
        "is_global_admin",
        "is_staff",
        "is_active",
        "tutor",
    )
    search_fields = (
        "username",
        "email",
        "first_name",
        "last_name",
        "tenant__name",
        "tenant__slug",
    )
    ordering = ("id",)
    autocomplete_fields = ("tutor", "tenant", "active_tenant")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return queryset.select_related("tenant", "active_tenant", "tutor")


@admin.register(EmailVerificationCode)
class EmailVerificationCodeAdmin(admin.ModelAdmin):
    """Códigos de verificación de 6 dígitos enviados por email"""

    list_display = (
        "user",
        "code",
        "code_type_display",
        "created_at",
        "expires_at",
        "is_used",
        "is_valid",
    )
    list_filter = ("is_used", "code_type", "created_at")
    search_fields = ("user__email", "code")
    readonly_fields = ("created_at", "user", "code", "expires_at")

    def code_type_display(self, obj):
        return obj.get_code_type_display()

    code_type_display.short_description = "Tipo"

    def is_valid(self, obj):
        return obj.is_valid()

    is_valid.boolean = True
    is_valid.short_description = "Válido"

    def has_add_permission(self, request):
        # No permitir crear manualmente
        return False

    is_valid.short_description = "Válido"


@admin.register(TeacherInvitationCode)
class TeacherInvitationCodeAdmin(admin.ModelAdmin):
    """Códigos de invitación para registro de profesores"""

    list_display = (
        "email",
        "code",
        "created_at",
        "expires_at",
        "used",
        "is_valid",
        "used_by",
    )
    list_filter = ("used", "created_at")
    search_fields = ("email", "code")
    readonly_fields = ("created_at", "used_at", "used_by", "code")
    exclude = ("created_by", "expires_at")
    actions = ["send_invitation_emails"]

    def is_valid(self, obj):
        return obj.is_valid()

    is_valid.boolean = True
    is_valid.short_description = "Válido"

    def save_model(self, request, obj, form, change):
        if not change:  # Solo cuando se crea
            obj.created_by = request.user
            obj.tenant = resolve_active_tenant(request, request.user)
            if not obj.code:
                obj.code = TeacherInvitationCode.generate_code()
            obj.expires_at = timezone.now() + timedelta(days=30)
        super().save_model(request, obj, form, change)

        # Enviar email con el código si es nuevo
        if not change:
            try:
                send_teacher_invitation_email(obj)
            except Exception as e:
                self.message_user(
                    request,
                    f"Código creado pero no se pudo enviar email: {str(e)}",
                    level="warning",
                )

    def send_invitation_emails(self, request, queryset):
        """Acción para reenviar emails de invitación"""
        sent = 0
        for invitation in queryset.filter(used=False):
            try:
                send_teacher_invitation_email(invitation)
                sent += 1
            except Exception:
                pass
        self.message_user(request, f"{sent} emails enviados exitosamente.")

    send_invitation_emails.short_description = "Enviar/Reenviar emails de invitación"


@admin.register(TutorInvitationCode)
class TutorInvitationCodeAdmin(admin.ModelAdmin):
    """Códigos de invitación para registro de acudientes"""

    list_display = (
        "student",
        "email",
        "code",
        "created_at",
        "expires_at",
        "used",
        "is_valid",
        "used_by",
    )
    list_filter = ("used", "created_at")
    search_fields = (
        "email",
        "code",
        "student__email",
        "student__first_name",
        "student__last_name",
    )
    readonly_fields = ("created_at", "used_at", "used_by", "code")
    exclude = ("created_by", "expires_at")
    actions = ["send_invitation_emails"]

    def is_valid(self, obj):
        return obj.is_valid()

    is_valid.boolean = True
    is_valid.short_description = "Válido"

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
            obj.tenant = (
                obj.student.tenant
                if obj.student_id
                else resolve_active_tenant(request, request.user)
            )
            if not obj.code:
                obj.code = TutorInvitationCode.generate_code()
            obj.expires_at = timezone.now() + timedelta(days=30)
        super().save_model(request, obj, form, change)

        if not change:
            try:
                send_tutor_invitation_email(obj)
            except Exception as e:
                self.message_user(
                    request,
                    f"Código creado pero no se pudo enviar email: {str(e)}",
                    level="warning",
                )

    def send_invitation_emails(self, request, queryset):
        sent = 0
        for invitation in queryset.filter(used=False):
            try:
                send_tutor_invitation_email(invitation)
                sent += 1
            except Exception:
                pass
        self.message_user(request, f"{sent} emails enviados exitosamente.")

    send_invitation_emails.short_description = "Enviar/Reenviar emails de invitación"


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    """Mensajes del formulario de contacto público"""

    list_display = (
        "id",
        "name",
        "email",
        "subject_display",
        "legal_consent_accepted",
        "message_preview",
        "created_at",
        "is_read",
    )
    list_filter = ("is_read", "subject", "created_at")
    search_fields = ("name", "email", "message")
    readonly_fields = (
        "created_at",
        "message_formatted",
        "legal_consent_accepted",
        "legal_consent_version",
        "legal_consent_accepted_at",
        "legal_consent_ip",
        "legal_consent_user_agent",
    )
    actions = ["mark_as_read", "mark_as_unread"]
    list_per_page = 20

    fieldsets = (
        ("Información del Remitente", {"fields": ("name", "email")}),
        ("Mensaje", {"fields": ("subject", "message_formatted")}),
        (
            "Consentimiento legal",
            {
                "fields": (
                    "legal_consent_accepted",
                    "legal_consent_version",
                    "legal_consent_accepted_at",
                    "legal_consent_ip",
                    "legal_consent_user_agent",
                )
            },
        ),
        ("Estado", {"fields": ("is_read", "created_at")}),
    )

    def subject_display(self, obj):
        """Mostrar el asunto en español"""
        return obj.get_subject_display()

    subject_display.short_description = "Asunto"

    def message_preview(self, obj):
        """Mostrar vista previa del mensaje en la lista"""
        if len(obj.message) > 100:
            return obj.message[:100] + "..."
        return obj.message

    message_preview.short_description = "Vista previa del mensaje"

    def message_formatted(self, obj):
        """Mostrar el mensaje completo con mejor formato en el detalle"""
        from django.utils.html import format_html

        return format_html(
            '<div style="background: #f8f9fa; padding: 15px; border-radius: 5px; '
            "border-left: 4px solid #007bff; white-space: pre-wrap; font-family: "
            'Arial, sans-serif; line-height: 1.6;">{}</div>',
            obj.message,
        )

    message_formatted.short_description = "Mensaje completo"

    def mark_as_read(self, request, queryset):
        """Marcar mensajes como leídos"""
        updated = queryset.update(is_read=True)
        self.message_user(request, f"{updated} mensaje(s) marcado(s) como leído(s).")

    mark_as_read.short_description = "Marcar como leído"

    def mark_as_unread(self, request, queryset):
        """Marcar mensajes como no leídos"""
        updated = queryset.update(is_read=False)
        self.message_user(request, f"{updated} mensaje(s) marcado(s) como no leído(s).")

    mark_as_unread.short_description = "Marcar como no leído"


@admin.register(WaitlistEntry)
class WaitlistEntryAdmin(admin.ModelAdmin):
    """Registros de la waitlist pública de la landing."""

    list_display = ("id", "name", "email", "created_at")
    list_filter = ("created_at",)
    search_fields = ("name", "email")
    readonly_fields = ("created_at",)
    ordering = ("-created_at",)
    list_per_page = 25


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    """Tickets de atención al cliente creados por administradores institucionales."""

    list_display = (
        "id",
        "tenant",
        "subject",
        "status",
        "created_by_email",
        "created_at",
        "resolved_at",
    )
    list_filter = ("status", "tenant", "created_at")
    search_fields = (
        "subject",
        "message",
        "created_by_email",
        "created_by__email",
        "tenant__name",
        "tenant__slug",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "created_by",
        "created_by_email",
        "resolved_at",
    )
    list_per_page = 25
    actions = ["mark_in_review", "mark_resolved", "reopen_tickets"]

    fieldsets = (
        (
            "Contexto",
            {
                "fields": (
                    "tenant",
                    "created_by",
                    "created_by_email",
                    "status",
                    "created_at",
                    "updated_at",
                    "resolved_at",
                )
            },
        ),
        (
            "Contenido",
            {
                "fields": (
                    "subject",
                    "message",
                )
            },
        ),
    )

    def _bulk_set_status(self, queryset, target_status):
        updated = 0
        for ticket in queryset:
            if ticket.status == target_status:
                continue
            ticket.status = target_status
            ticket.save(update_fields=["status", "resolved_at", "updated_at"])
            updated += 1
        return updated

    def mark_in_review(self, request, queryset):
        updated = self._bulk_set_status(queryset, SupportTicket.Status.IN_REVIEW)
        self.message_user(
            request,
            f"{updated} ticket(s) marcados como En revisión.",
        )

    mark_in_review.short_description = "Marcar como En revisión"

    def mark_resolved(self, request, queryset):
        updated = self._bulk_set_status(queryset, SupportTicket.Status.RESOLVED)
        self.message_user(
            request,
            f"{updated} ticket(s) marcados como Resueltos.",
        )

    mark_resolved.short_description = "Marcar como Resuelto"

    def reopen_tickets(self, request, queryset):
        updated = self._bulk_set_status(queryset, SupportTicket.Status.OPEN)
        self.message_user(
            request,
            f"{updated} ticket(s) reabiertos.",
        )

    reopen_tickets.short_description = "Reabrir tickets (Abierto)"


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "public_id",
        "slug",
        "status",
        "owner",
        "current_members_count",
        "trial_ends_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("name", "slug", "owner__email")
    readonly_fields = ("public_id", "created_at", "updated_at")
    autocomplete_fields = ("owner",)


@admin.register(TenantAccessAudit)
class TenantAccessAuditAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at",
        "user",
        "tenant",
        "action",
        "ip_address",
    )
    list_filter = ("action", "tenant", "created_at")
    search_fields = ("user__email", "tenant__name", "tenant__slug", "ip_address")
    readonly_fields = (
        "created_at",
        "user",
        "tenant",
        "action",
        "ip_address",
        "user_agent",
    )

    def has_add_permission(self, request):
        return False


@admin.register(GlobalSupportAccessAudit)
class GlobalSupportAccessAuditAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at",
        "user",
        "action",
        "previous_expires_at",
        "new_expires_at",
        "ip_address",
    )
    list_filter = ("action", "created_at")
    search_fields = ("user__email", "reason", "ip_address")
    readonly_fields = (
        "created_at",
        "user",
        "action",
        "reason",
        "previous_expires_at",
        "new_expires_at",
        "ip_address",
        "user_agent",
    )

    def has_add_permission(self, request):
        return False


@admin.register(TenantCommercialAudit)
class TenantCommercialAuditAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at",
        "tenant",
        "action",
        "get_actor_email",
    )
    list_filter = ("tenant", "action", "created_at")
    search_fields = ("tenant__name", "tenant__slug", "actor__email", "reason")
    readonly_fields = (
        "id",
        "tenant",
        "action",
        "reason",
        "previous_data",
        "new_data",
        "actor",
        "ip_address",
        "user_agent",
        "created_at",
    )

    def get_actor_email(self, obj):
        return obj.actor.email if obj.actor else None

    get_actor_email.short_description = "Actor"

    def has_add_permission(self, request):
        return False


@admin.register(TenantOperationAudit)
class TenantOperationAuditAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "created_at",
        "tenant",
        "actor_email",
        "category",
        "action",
        "method",
        "status_code",
    )
    list_filter = ("category", "method", "tenant", "created_at")
    search_fields = (
        "actor_email",
        "summary",
        "action",
        "path",
        "tenant__name",
        "tenant__slug",
    )
    readonly_fields = (
        "created_at",
        "tenant",
        "actor",
        "actor_email",
        "category",
        "action",
        "summary",
        "method",
        "path",
        "view_name",
        "target_type",
        "target_id",
        "status_code",
        "metadata",
        "ip_address",
        "user_agent",
    )

    def has_add_permission(self, request):
        return False
