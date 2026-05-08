# 0003: Failover automático multi-proveedor para emails

- **Estado:** Aceptada
- **Fecha:** 2026-05-08

## Contexto y Problema

Los emails transaccionales son un punto crítico del sistema: se usan para registrar usuarios (códigos OTP), resetear contraseñas e invitar profesores. 

Si dependemos de un solo proveedor de SMTP/API (ej. solo SendGrid o solo Mailgun), corremos el riesgo de:
1. Caídas del servicio del proveedor.
2. Llegar al límite de cuota de la capa gratuita, lo que bloquea el registro de nuevos usuarios en la plataforma.
3. Bloqueos temporales por falsos positivos de spam.

## Decisión

Implementamos un sistema de **failover de email custom** (`email_delivery.py`) que usa llamadas directas a las APIs HTTP de los proveedores en lugar del protocolo SMTP estándar. 

El orden está definido por la variable de entorno `EMAIL_PROVIDER_ORDER=brevo,resend,mailersend,mailtrap,django`. Si Brevo falla (timeout o cuota excedida), el sistema marca a Brevo en cooldown por 5 minutos y automáticamente reintenta el mismo correo con Resend, y así sucesivamente.

## Consecuencias

- ✅ **Positivo:** Resiliencia altísima. Es virtualmente imposible que los 4 proveedores se caigan al mismo tiempo.
- ✅ **Positivo:** Maximiza los "free tiers" (capas gratuitas). Si consumimos los 300 emails/día de Brevo, pasamos transparente a los siguientes.
- ❌ **Negativo:** Mayor complejidad de código. Tenemos que mantener las lógicas de serialización JSON específicas de la API de cada proveedor en lugar de usar un simple cliente SMTP unificado.
- ⚠️ **Riesgo:** Si un correo masivo se dispara y el primer proveedor está caído, la latencia de enviar el correo se sumará a los intentos fallidos de los proveedores caídos antes de lograr éxito. (Se mitiga con timeouts muy cortos, ej: 8 segundos).
