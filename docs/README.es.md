# Training System

Sistema de formación, creación de cursos y evaluación alojado por una organización.

**[Probar la demo](https://teddashh.github.io/Training-System/demo/)** · Usa datos simulados. Los cambios se conservan en esta pestaña durante el día. Pulsa **Restablecer** para volver a empezar.

[English](../README.md) · [繁體中文](README.zh-TW.md)

## Haz un curso SCORM 2004 y después presenta el examen

La orden indica 120 piezas. En el carro hay 108. En **Las doce piezas que faltan**, ajusta el contador, compara los lotes y decide qué puede enviar el siguiente turno. Los otros casos te invitan a comprobar una transferencia, verificar una promesa de entrega redactada por IA y recuperar una sección perdida de un documento.

[Las doce piezas que faltan](https://teddashh.github.io/Training-System/demo/?lang=es&course=handover) · [La transferencia de las cuatro](https://teddashh.github.io/Training-System/demo/?lang=es&course=payments) · [¿Prometimos la entrega?](https://teddashh.github.io/Training-System/demo/?lang=es&course=ai) · [Cuatro copias y un plazo](https://teddashh.github.io/Training-System/demo/?lang=es&course=digital-tools)

![Una responsable de turno compara el contenido del carro con la orden de trabajo antes del envío.](screenshots/handover-es.png)

Sigue los ejemplos de las tres lecciones y repasa la lista de control. En **Práctica guiada** puedes probar tus decisiones y recibir comentarios. Es opcional y no se califica. Puedes guardar tu progreso y retomarlo más tarde.

Pulsa **Completar curso**, guarda y cierra el material. En la misma ficha, pulsa **Ver instrucciones**. En el examen te espera otra orden, la B62. Hay piezas pendientes de inspección y otras que requieren correcciones. ¿Cuántas puedes enviar? Cada examen tiene cinco preguntas y dura diez minutos. Necesitas un 80 % para aprobar y dispones de dos intentos como máximo. El orden de las preguntas y las opciones es aleatorio.

Como administrador, abre **Actividad del grupo** para dejar comentarios. La plataforma registra la nota del examen por separado. **SCORM ZIP del curso** descarga las lecciones y la práctica en el idioma elegido. El paquete registra la finalización sin nota. Si lo subes a otra plataforma, asigna el examen allí por separado.

En **Configuración del curso → Evaluación del curso**, marca **Abrir el examen al completar el curso** para un curso a tu ritmo con un examen para participantes vinculados. Los nuevos borradores de Taiwán y EE. UU. ya tienen esta opción activa. Se conservan los ajustes anteriores. Otra asignación, invitación o curso puede dar acceso por separado. [Configurar el acceso](OPERATIONS.md#regional-courses-and-exams).

Para probarlo en tu instalación, descarga como administrador el ZIP y el **Examen de muestra con respuestas (JSON)** de la misma ficha. Sube el ZIP como curso a tu ritmo. En **Evaluación del curso → Importar un borrador de examen**, selecciona el JSON, revisa el título y el número de preguntas y pulsa **Importar borrador**. Comprueba las preguntas y la condición de acceso. Publica el curso y el examen por separado. Las respuestas de ejemplo son públicas. Sustituye las preguntas antes de una evaluación real.

Puedes vincular varios exámenes a un curso. La ficha muestra el resultado y el tiempo de espera de cada examen disponible. Con 10.000 registros locales, la mediana de procesamiento de la primera página de actividad pasó de 3,051 a 0,489 ms. [Formato de importación en inglés](OPERATIONS.md#import-a-companion-exam) · [Auditoría en chino tradicional](E2E-AUDIT.zh-TW.md)

En el relevo de turno, concilia el recuento del carro con la etiqueta de retención. En los otros tres cursos, contrasta los documentos y anota la evidencia. Puedes descargar la lista de control como HTML para usarla sin conexión. El reproductor guarda el trabajo pendiente. Un error de práctica permite repasar el ejemplo. Tras la evaluación de la galería, cada lección que conviene repasar aparece una sola vez. El repaso conserva la finalización registrada.

Abre **Recursos docentes** para descargar el ejemplo público con respuestas. Redacta preguntas propias antes de evaluar al personal. En tu instalación, si el examen obligatorio se suspende, se puede volver al curso desde el resultado. Si se sustituye el paquete o se abre la misma lección de un solo SCO en otro dispositivo, vuelve a abrir el curso. Se conserva el crédito ya obtenido.

## Importar la biblioteca original como borradores

Los 60 cursos incluyen 163 ejercicios opcionales. Los 20 exámenes tienen 100 situaciones distintas con explicaciones. En una instalación nueva y aislada, define el directorio de paquetes, la URL, el archivo de sesión de administración protegido (modo 600), una ruta nueva para el registro y el identificador del administrador. Activa el entorno del servidor y ejecuta los comandos desde la raíz del proyecto.

```bash
python3 scripts/build_original_library.py --output "$PACKAGES"
python3 scripts/import_original_library.py --url "$TRAINING_URL" --auth "$AUTH_FILE" \
  --packages "$PACKAGES" --record "$RECEIPT" --expected-admin "$ADMIN_ID" --link-finals
```

Con `--link-finals`, se habilitan 17 exámenes tras completar el curso correspondiente. Tres exámenes de desarrollo abarcan varios cursos y quedan independientes. Sin esa opción todos quedan independientes. Para reanudar, conserva los paquetes, el registro y la opción originales. Revisa y publica los borradores por separado. No se crean inscripciones ni se envía correo.

Al cargar la biblioteca regional solo cuando se elige Taiwán o EE. UU., la mediana de JavaScript decodificado para las cuatro fichas bajó de 593.003 a **509.436 bytes** (14,1 %). Tras el calentamiento se alternaron siete sesiones nuevas por versión en Chromium local con el mismo texto visible.

## Exigir un examen para completar la capacitación

Al añadir cursos de Taiwán o de Estados Unidos o importar un examen, marca **Exigir que se apruebe el examen para completar la capacitación**. En un curso a ritmo propio también puedes elegir **Hacer obligatorio el examen**. El borrador debe estar vinculado solo a ese curso, dirigido a sus participantes y sin invitaciones ni intentos. Revisa y publica el curso y el examen por separado.

Primero hay que terminar las lecciones. Una asignación directa o un enlace de invitado no permite saltarlas. Si el primer intento falla, la asignación sigue pendiente. El informe muestra **Capacitación aprobada** cuando se aprueban todos los exámenes obligatorios publicados. El historial conserva la fecha de fin del curso. La asignación registra cuándo se cumplió el último requisito. Los cursos existentes conservan su configuración.

En una prueba local con SQLite y 120 exámenes, 24 de ellos obligatorios, la mediana del tiempo para comprobar el acceso bajó de 21,09 a 15,23 ms. Los resultados coincidieron en las 153 comparaciones alternadas. [Guía y API](OPERATIONS.md#mandatory-training)

## Qué puedes hacer

- Aprender: realizar cursos, continuar lecciones SCORM y seguir la formación obligatoria.
- Crear: preparar lecciones en Studio, importar texto de documentos o cargar paquetes SCORM.
- Organizar sesiones: programar formación, inscribir personas y registrar asistencia.
- Evaluar: crear exámenes, reutilizar preguntas y corregir respuestas escritas.
- Consultar informes: ver finalización, resultados y análisis de preguntas; exportar registros.
- Administrar: gestionar personas, roles, organización, inicio de sesión y correo.

## Empezar con un curso y su examen

[Abre la configuración de la demo](https://teddashh.github.io/Training-System/demo/?route=%2FTraining-System%2Fdemo%2Fsettings) y pulsa **Explorar cursos**. En tu instalación, entra como superadministrador y abre **Configuración → Configuración → Explorar cursos**.

| País | Contenido | Ejemplos de decisiones |
| --- | --- | --- |
| Taiwán | 12 cursos en chino tradicional | Entregar una orden al turno siguiente, aislar un lote o atender una consulta sobre facturas electrónicas |
| Estados Unidos | 12 cursos en inglés | Verificar cambios de pago por ACH, rastrear un envío o corregir un fichaje olvidado |

Despliega un curso para revisar tres lecciones, cinco preguntas y las respuestas explicadas. Selecciona uno o varios cursos y pulsa **Añadir borradores**. Cada curso incluye un examen vinculado. Adapta los procedimientos y publica el curso y el examen por separado. Si repites la importación, se conservan tus cambios.

Los dos catálogos suman **72 lecciones y 120 preguntas**. Cambiar el país mantiene el idioma de la interfaz. Consulta la [vista del catálogo](screenshots/curriculum-es.png), la [API y la actualización](OPERATIONS.md#regional-courses-and-exams) y los [cambios de las fuentes](../UPSTREAMS.md).

Studio admite 33 tipos de bloque, incluidas las tarjetas. En una prueba local con SQLite y 400 versiones, la mediana de la consulta del historial bajó de 46,0 a **16,2 ms** con resultados idénticos. [Método de medición](../UPSTREAMS.md#version-history-measurement)

## De la inscripción a la evaluación

Configura los requisitos previos, el plazo de inscripción y el instructor. Combina secciones propias con lecciones SCORM. En **Exámenes**, selecciona grupos de preguntas, prueba el examen y supervisa las respuestas guardadas. Revisa las notas o concede otro intento. Puedes configurar Safe Exam Browser. Las [preguntas de programación](DEPLOYMENT.md#optional-program-grading) necesitan un evaluador aislado.

En pruebas locales, repetir la importación de 12 cursos pasó de **12 consultas a una**. Para 501 inicios simultáneos de examen, la mediana bajó de 29,530 a 16,719 segundos. [Condiciones y tiempos de informes](../UPSTREAMS.md#training-workloads)

## Inicio rápido

Instala Docker Engine y Compose v2. Desde la raíz del repositorio:

```bash
cp .env.example .env
chmod 600 .env
```

Edita `.env`: sustituye `SECRET_KEY` y `POSTGRES_PASSWORD` por valores aleatorios distintos. Mantén `DEBUG=true` para esta prueba local y establece `DEMO_MODE=false`. Deja vacías las credenciales de proveedores.

```bash
docker compose up --build -d --wait
docker compose exec api python manage.py createsuperuser --username training-admin
docker compose exec api python manage.py shell -c "from training.models import User; u=User.objects.get(username='training-admin'); u.role='admin'; u.save(update_fields=['role'])"
```

Introduce el correo y la contraseña del administrador cuando se soliciten. El último comando concede a esa cuenta el rol de plataforma **Superadministrador** (Super administrator).

Abre <http://localhost:8080> e inicia sesión. En la barra lateral, abre **Configuración** y luego la pestaña **Configuración** (Settings → Settings); establece el nombre y logotipo, los idiomas, el inicio de sesión y el correo. Guarda y, si el correo está habilitado, pulsa **Enviarme un correo de prueba** (Send test email to me).

Este entorno es una prueba local. Sigue [Primeros pasos](GETTING-STARTED.md) para el primer flujo y [Despliegue](DEPLOYMENT.md) para HTTPS y producción.

## Adáptalo a tu organización

Establece el nombre y carga un logotipo en Configuración. Puedes habilitar inglés, chino tradicional o español para la interfaz. El contenido creado conserva su idioma original.

Elige Microsoft Entra ID, Google Workspace o cuentas locales con contraseña y códigos por correo. Los códigos requieren un servicio de correo operativo. Para el correo, elige servidor SMTP, buzón de Microsoft 365 o desactivado.

Los valores controlados por el servidor muestran **Configurado por el servidor** (Set by the server). Los paquetes `BRAND` cambian los colores durante la compilación; consulta la [guía de marca](../DESIGN.md#brand-packs).

![Configuración de la organización](screenshots/settings.png)
![Configuración del inicio de sesión](screenshots/settings-sign-in.png)

## Pantallas

[Cursos](screenshots/courses.png) · [Studio](screenshots/studio.png) · [Sesiones](screenshots/sessions.png) · [Examen](screenshots/exam.png) · [Análisis](screenshots/insights.png) · [Móvil](screenshots/mobile.png)

## Documentación

| Guía | Para qué sirve |
| --- | --- |
| [Primeros pasos](GETTING-STARTED.md) | Preparar el primer flujo de formación |
| [Despliegue](DEPLOYMENT.md) | Instalar, configurar, respaldar y actualizar |
| [Operaciones](OPERATIONS.md) | Gestionar personas, cursos, sesiones, exámenes e informes |
| [Biblioteca inicial](course-library-sources.md) | Crear e importar 60 cursos en borrador |
| [Integraciones](INTEGRATIONS.md) / [API](SIMPLE-TRAINING-API.md) | Revisar la integración del código y los contratos de API |
| [Seguridad](../SECURITY.md) / [Diseño](../DESIGN.md) | Revisar los límites de confianza y los paquetes de marca |
| [Auditoría del código de origen](UPSTREAM-AUDIT.md) | Consultar funciones implementadas y pendientes |

## Desarrollo

Usa Python 3.13 y Node.js 24:

```bash
python3.13 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python scripts/pillow_backport.py
npm ci --prefix frontend
npm ci --prefix vendor/scormly
DEBUG=true .venv/bin/python backend/manage.py check
python3 scripts/check_upstream_audit.py
```

En Linux, instala un compilador de C y las cabeceras de Python 3.13 para verificar el parche de Pillow. Docker ya incluye este paso.

La [guía de desarrollo local](DEPLOYMENT.md#develop-locally) explica las migraciones y el arranque de servicios. Las comprobaciones incluyen pruebas de Django, las dos compilaciones de frontend, pruebas unitarias del frontend y pruebas de Studio. Las pruebas de concurrencia necesitan PostgreSQL; los flujos de navegador necesitan un entorno de prueba aislado y en funcionamiento.

## Estado y límites

Es un espacio para una sola organización. La equivalencia con las funciones de los proyectos de origen está incompleta; la auditoría registra lo pendiente. Verifica el acceso, el correo, la restauración y la carga prevista en tu despliegue.

Los paquetes SCORM 1.2 y 2004 admiten varias lecciones. Las secuencias 2004 incluyen requisitos previos, controles por capítulo, límites de intentos, selección, retroceso y reintentos. Revisa los [límites de importación](INTEGRATIONS.md#scorm-navigation). La versión no incluye certificación SCORM completa, importación cmi5, un LRS xAPI, vigilancia por cámara, respuestas por archivo ni OCR.

## Licencia

El código nuevo usa [BSD de 3 cláusulas](../LICENSE). El código de origen conservado mantiene su propia licencia; consulta los [avisos de terceros](../THIRD_PARTY_NOTICES.md).

[FOSSEE Yaksh](https://github.com/FOSSEE/online_test) aporta el código de evaluación conservado y la base para migraciones.

[Scormly](https://github.com/dmmat/Scormly) aporta el editor de cursos integrado y el reproductor exportado.
