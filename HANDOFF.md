# HANDOFF — Salvest Gestiones / Automatización de facturas

## 0. Propósito de este documento

Este handoff resume el estado **real y más reciente** del proyecto justo antes de que se agotaran los créditos de Codex el 17 de agosto de 2026. Está pensado para que otra IA agentica (otra cuenta de Codex, Claude Code, Cursor, etc.) pueda retomar el trabajo sin leer toda la conversación histórica.

**Regla principal para el siguiente agente:** el repositorio y el entorno desplegado tienen prioridad sobre cualquier descripción histórica. Antes de modificar nada, inspecciona `git status`, `git log`, los archivos de configuración no secretos, el estado de producción y los tests.

---

# 1. Objetivo del producto

Salvest Gestiones necesita automatizar la recepción y clasificación de facturas de comunidades de propietarios.

El sistema debe:

1. Leer buzones de correo por IMAP.
2. Detectar correos relacionados con facturas.
3. Extraer adjuntos PDF.
4. Evitar reprocesar mensajes o documentos duplicados.
5. Enviar la factura a OpenAI para extraer un JSON estructurado.
6. Identificar comunidad, proveedor y tipo de servicio usando los maestros reales.
7. Archivar el PDF en Google Drive siguiendo la estructura de carpetas acordada.
8. Mover el correo en IMAP a una carpeta de comunidad o a una carpeta de revisión/error.
9. Guardar toda la trazabilidad en MySQL.
10. Exponer una interfaz administrativa muy sencilla para una persona no técnica.

El producto ha evolucionado desde un prototipo Python/SQLite/Docker a una aplicación PHP/MySQL desplegada en IONOS. El código Python inicial es histórico; la aplicación PHP es la línea activa de producto.

---

# 2. Estado actual de alto nivel

## Producción

- Aplicación desplegada en: `https://salvest.germanmallo.com/`
- Repositorio GitHub: `Dreiko98/salvest_gestiones`
- Rama principal: `main`
- Último commit conocido al cerrar la conversación:
  - `123ce81 Apply Salvest visual identity to admin panel`
- Salud de producción comprobada con HTTP 200.
- Los recursos visuales (logo, CSS, JS y fuentes locales) devuelven HTTP 200.
- La interfaz fue revisada visualmente en escritorio y móvil.

## Extractor IA activo

**OpenAI es el extractor activo.**

Hubo un intento temporal de migración a Claude/Anthropic (`fe2605f`), pero se hizo rollback completo mediante:

- `7952cef Revert "Switch invoice extraction to Claude Sonnet"`

Después se siguieron desarrollando funciones sobre OpenAI. En el estado final:

- No debe usarse Claude.
- No debe añadirse `ANTHROPIC_API_KEY`.
- La lógica productiva permanece en OpenAI.

## Automatización

El worker desplegado se invoca mediante GitHub Actions aproximadamente cada 5 minutos.

Esto es importante: en conversaciones anteriores se habló de 60–90 segundos, pero **el mecanismo productivo conocido al final es GitHub Actions cada 5 minutos**. Para llegar realmente a 90 segundos habría que migrar a un proceso residente o cron nativo del servidor.

---

# 3. Arquitectura activa

La aplicación activa está bajo `php-app/` dentro del proyecto original y utiliza:

- PHP 8.2+
- MySQL 8
- Aplicación PHP sin framework pesado
- SFTP para despliegue en IONOS
- GitHub Actions para ejecutar el ciclo periódico
- IMAP para buzones
- OpenAI para extracción estructurada
- Google Drive API para archivo documental

Componentes principales observados durante el desarrollo:

```text
php-app/
├── public/
│   ├── index.php
│   └── assets/
│       ├── app.css
│       ├── app.js
│       ├── fonts.css
│       ├── logoSalvest.png
│       ├── fredoka-latin.woff2
│       ├── inter-latin.woff2
│       └── jetbrains-mono-latin.woff2
├── src/
│   ├── WebApp.php
│   ├── Worker.php
│   ├── ImapClient.php
│   ├── MimeParser.php
│   ├── OpenAIExtractor.php
│   ├── Classifier.php
│   ├── Archiver.php / DriveInvoiceArchiver.php
│   ├── MailboxProvider.php
│   ├── Crypto.php
│   ├── Database.php
│   └── ...
├── database/
│   └── schema.sql
├── config/
│   ├── config.example.php
│   └── archivos privados NO versionados
├── bin/
├── tests/
│   └── run.php
├── .github/workflows/
│   └── process-invoices.yml
├── README.md
├── DEPLOYMENT.md
└── FUNCIONAMIENTO_END_TO_END.md
```

Los nombres exactos deben verificarse contra el repositorio, porque algunos módulos fueron renombrados o ampliados durante el proyecto.

---

# 4. Flujo end-to-end

El flujo funcional esperado es:

```text
Correo IMAP
→ detectar mensaje candidato
→ descargar adjuntos PDF
→ validar archivo
→ deduplicar
→ OpenAI
→ JSON estructurado
→ validar comunidad/proveedor contra maestros
→ clasificar
→ decidir destino
→ archivar en Google Drive
→ registrar trazabilidad en MySQL
→ mover correo a carpeta IMAP apropiada
```

## Correo reconocido y clasificado

- El PDF se archiva.
- El correo se mueve a:

```text
Facturas/{comunidad}
```

## Varias comunidades / ambigüedad

Mover a:

```text
Facturas/Pendientes de revisión
```

## Comunidad desconocida / clasificación insuficiente

Mover a:

```text
Facturas/Sin clasificar
```

## Error técnico

Mover a:

```text
Facturas/Errores
```

## Correo que no tiene relación con facturas

Debe permanecer intacto en `INBOX`. Esto es una decisión de producto importante: el sistema debe limpiar la bandeja de entrada únicamente de facturas procesadas, sin interferir con otros correos de la empresa.

---

# 5. Maestros reales importados

Se llegó a personalizar el sistema con datos reales de Salvest.

Último estado confirmado:

- 65 comunidades.
- 39 proveedores únicos.
- 292 relaciones comunidad–proveedor.
- Códigos 75, 115 y 118 incluidos.
- Códigos 100 y 200 excluidos.
- La importación se hizo transaccionalmente para no dejar estados parciales.
- El histórico de correo/adjuntos se conservó al sustituir los datos maestros.

Regla de clasificación importante:

- La comunidad y el proveedor no se aceptan únicamente porque el modelo los sugiera.
- Deben validarse contra los maestros reales.
- El proveedor debe pertenecer a los proveedores permitidos para la comunidad seleccionada.
- Si los cruces no son suficientemente coherentes, el documento debe pasar a revisión en vez de forzar una coincidencia.

---

# 6. Google Drive

La integración con Google Drive fue probada y posteriormente usada para crear una estructura de prueba real.

Se confirmó:

- 65 carpetas `<código> - <COMUNIDAD>`.
- Cada comunidad tiene `Doc año en Vigor`.
- No se crearon carpetas administrativas innecesarias.
- La creación es idempotente: reutiliza carpetas existentes y crea solamente las que faltan.

Las credenciales de Drive, refresh tokens/JSON y cualquier archivo de servicio se mantienen fuera de Git.

## Regla de estructura anual — MUY IMPORTANTE

La estructura se corrigió durante el proyecto.

Para el **año en curso**, NO debe existir una carpeta con el año.

Ejemplo en 2026:

```text
01 - LES ERES 3/
└── Doc año en Vigor/
    ├── ELECTRICIDAD/
    │   └── 2026-08-17_IBERDROLA_DEMO-001.pdf
    ├── AGUA/
    ├── ASCENSOR/
    └── ...
```

No debe ser:

```text
Doc año en Vigor/2026/ELECTRICIDAD/...
```

Al comenzar 2027, el sistema debe cerrar 2026 automáticamente:

```text
Doc año en Vigor/
├── 2026/
│   ├── ELECTRICIDAD/
│   ├── AGUA/
│   └── ...
├── ELECTRICIDAD/    ← nuevas facturas de 2027
├── AGUA/
└── ...
```

La lógica de cierre anual debe:

1. Crear la carpeta del año que termina.
2. Mover las facturas del año anterior dentro de esa carpeta manteniendo categorías.
3. Dejar las categorías directas listas para el nuevo año.
4. Ser idempotente.
5. Registrar en MySQL que el cierre ya ocurrió.
6. Poder recuperarse si se interrumpe.
7. Nunca sobrescribir; usar sufijos como `(2)`, `(3)`, etc.

También se contempló:

- Factura atrasada de un año anterior → directamente a `<año>/<categoría>/`.
- Factura con fecha futura → revisión.
- El cierre debe funcionar para todas las comunidades.
- Solo deben moverse facturas/PDF; no carpetas o documentos administrativos no relacionados.

Commit histórico de esta corrección:

- `a33690e Archive current-year invoices without year folder`

---

# 7. Convención de nombres de factura

La versión personalizada evolucionó a un nombre parecido a:

```text
AAAA-MM-DD_PROVEEDOR[_NUMFACTURA].pdf
```

Se añadieron controles para colisiones:

```text
archivo.pdf
archivo (2).pdf
archivo (3).pdf
```

Verificar en el código actual la función canónica porque esta regla sustituyó convenciones anteriores del prototipo Python.

---

# 8. Idempotencia y duplicados

Desde el prototipo se adoptó deduplicación por SHA-256 del contenido del PDF.

Principio funcional que debe mantenerse:

- Una factura idéntica no debe volver a consumir API.
- Renombrar el mismo PDF no debe engañar al sistema.
- Reenviar el mismo PDF por otro buzón tampoco debería volver a procesarlo.

En la versión PHP/MySQL se confirmó que la idempotencia forma parte de la trazabilidad productiva.

Antes de modificar esta lógica, revisar las restricciones/índices actuales de MySQL y las tablas de mensajes/adjuntos.

---

# 9. Buzones IMAP

Inicialmente se trabajó con tres buzones IONOS, que llegaron a funcionar correctamente.

Posteriormente la interfaz se amplió para admitir dos proveedores conocidos:

- IONOS
- Gmail

## IONOS

Perfil conocido:

```text
imap.ionos.es
puerto 993
SSL/TLS
```

## Gmail

Perfil conocido:

```text
imap.gmail.com
puerto 993
SSL/TLS
```

El formulario no debe permitir servidores arbitrarios si el código final mantiene la política de perfiles cerrados.

Reglas importantes:

- Una cuenta nueva puede guardarse desactivada.
- “Probar conexión” debe funcionar aunque esté desactivada.
- El worker solo procesa cuentas activas.
- Las contraseñas IMAP se guardan cifradas y nunca deben volver a mostrarse en la interfaz.

Hubo una contraseña de aplicación Gmail pegada accidentalmente en la conversación original. **No reutilizar ninguna credencial copiada de esa conversación. Debe considerarse comprometida y revocarse/rotarse.**

---

# 10. OpenAI

El producto final sigue con OpenAI.

Histórico relevante:

1. Se construyó con OpenAI.
2. Se intentó migrar a Claude Sonnet.
3. La migración no se desplegó porque faltaba validar una API key de Anthropic.
4. El usuario decidió hacer rollback y seguir con OpenAI.
5. El rollback quedó publicado y producción nunca dejó de utilizar OpenAI.

No reintroducir Anthropic salvo petición explícita futura.

El esquema de extracción había evolucionado para incluir información como:

- comunidad: código/nombre/CIF/dirección
- proveedor y CIF
- fecha
- número de factura
- importe
- moneda
- tipo de servicio
- CUPS / contrato / referencia cuando exista

El modelo debe extraer; la aplicación valida contra los maestros.

---

# 11. MySQL y trazabilidad

La migración desde SQLite a MySQL fue completada antes de la personalización final.

MySQL almacena, entre otras cosas:

- configuración administrativa
- comunidades
- proveedores
- relaciones comunidad–proveedor
- buzones
- trazabilidad de mensajes y adjuntos
- decisiones de clasificación
- idempotencia/deduplicación
- configuración relativa a almacenamiento
- datos necesarios para revisión manual

No asumir nombres de tabla concretos sin revisar `database/schema.sql` y las migraciones presentes.

Las contraseñas de buzones se cifran mediante la clave maestra de aplicación.

---

# 12. Interfaz administrativa — filosofía de producto

La interfaz se simplificó deliberadamente porque la usuaria objetivo es una persona administrativa sin perfil técnico.

La UX no debe exponer conceptos innecesarios.

La navegación fue reducida/simplificada varias veces. El principio actual es:

- mostrar solo acciones de negocio
- ocultar opciones técnicas de soporte
- evitar dashboards cargados de métricas
- mostrar “Todo está al día” cuando no hay incidencias
- mostrar “Revisar” únicamente si existe un problema real

En etapas anteriores se redujo el menú a elementos como:

- Inicio
- Comunidades
- Proveedores
- Correos
- Carpeta de destino / almacenamiento
- Revisar cuando corresponda

Verificar el menú exacto del commit actual porque el rediseño visual final volvió a hablar de seis secciones.

## Configuración de almacenamiento

La idea final no fue implementar un explorador de archivos del PC desde el navegador, porque una web dentro de Docker/servidor no puede seleccionar libremente carpetas locales del host.

Se decidió mantener el selector/ruta existente y evitar complicar esta parte.

---

# 13. Acciones administrativas

Se implementó eliminación permanente además de archivar/desactivar.

Hay botones rojos `Eliminar` en:

- Comunidades
- Proveedores
- Correos

La eliminación:

- requiere confirmación
- está protegida con CSRF
- se ejecuta dentro de una transacción MySQL
- revierte toda la operación si algo falla

Al eliminar:

- Correo: elimina el buzón y su histórico en la aplicación.
- Comunidad: elimina alias, identificadores y relaciones asociadas.
- Proveedor: elimina alias y relaciones.
- No borra PDFs ni carpetas de Google Drive.
- No borra mensajes del servidor IMAP.

`Archivar/Desactivar` sigue existiendo como alternativa reversible.

Commit histórico:

- `f3da38b Add permanent deletion controls to admin UI`

---

# 14. Seguridad

Medidas implementadas/confirmadas en distintos momentos:

- Contraseñas IMAP cifradas.
- `.gitignore` para credenciales y archivos privados.
- Configuración privada no accesible desde web.
- Directorios como `src/`, `config/` y `database/` devolvían 403 en producción.
- CSRF en formularios sensibles.
- Protección de login tras varios intentos fallidos.
- Tokens y credenciales de Google fuera del repositorio.
- Secretos de GitHub Actions almacenados como secrets.

**Nunca copiar secretos desde el Markdown histórico a un nuevo agente.** El archivo original contiene credenciales que se mostraron en conversación. Tratar todas las credenciales expuestas allí como sensibles y potencialmente comprometidas.

Antes de cualquier despliegue, ejecutar un escaneo de secretos y revisar `git status`/`git diff`.

---

# 15. Identidad visual final

La última tarea completada fue un rediseño visual completo de la interfaz con identidad Salvest.

Estado final confirmado:

- Logo Salvest en login, sidebar y cabecera móvil.
- Sidebar negra fija en desktop.
- Navegación móvil con hamburguesa y panel lateral superpuesto.
- Tipografías locales:
  - Fredoka
  - Inter
  - JetBrains Mono
- Sin dependencia en producción de Google Fonts.
- Tarjetas con radio 16 px.
- Inputs/botones con radio 10 px.
- Tablas densas con filas alternas.
- Códigos/datos técnicos con fuente monoespaciada.
- Identificador circular para comunidades.
- Estados salvia y teja.
- Login rediseñado.
- `Revisar` con metadatos operativos y estado vacío.
- Mejoras de accesibilidad (`aria-current`, `aria-expanded`, Escape, foco visible).
- Respeto por `prefers-reduced-motion`.

## Accesibilidad cromática

Se calculó contraste:

- `#B8503B` sobre blanco: 4.94:1
- sobre gris claro: 4.49:1, demasiado justo

Por ello para texto teja se usa:

```text
#8F3526
```

con contraste aproximadamente:

- 7.76:1 sobre blanco
- 7.05:1 sobre gris claro

`#B8503B` se conserva para indicadores, bordes/fondos de estado donde corresponda.

## Recursos locales

```text
public/assets/logoSalvest.png
public/assets/fonts.css
public/assets/app.css
public/assets/app.js
public/assets/fredoka-latin.woff2
public/assets/inter-latin.woff2
public/assets/jetbrains-mono-latin.woff2
```

No compartir/exportar los archivos de fuente fuera del proyecto.

Último commit conocido:

```text
123ce81 Apply Salvest visual identity to admin panel
```

Backup visual previo creado localmente:

```text
/tmp/salvest-prebrand-20260817
```

No asumir que ese `/tmp` sigue existiendo en otra máquina/sesión.

---

# 16. Pruebas y validaciones

El número de pruebas fue creciendo durante el proyecto. Los resultados históricos no deben mezclarse.

**Estado final justo antes del corte de créditos:**

```text
13 pruebas superadas
Sintaxis PHP correcta
Health de producción HTTP 200
Recursos visuales HTTP 200
Revisión visual desktop + móvil realizada
OpenAI y lógica funcional intactos
```

Durante fases anteriores hubo suites más grandes (por ejemplo 66–68 pruebas) en el prototipo Python/Flask previo a la migración definitiva a PHP. No interpretar esas cifras como la suite PHP actual.

La comprobación canónica actual parece ser:

```bash
php tests/run.php
```

Además:

```bash
php -l src/WebApp.php
```

y preferiblemente lint de todos los PHP, `git diff --check` y escaneo de secretos.

---

# 17. Documentación existente

Consultar antes de modificar arquitectura:

```text
php-app/README.md
php-app/DEPLOYMENT.md
php-app/FUNCIONAMIENTO_END_TO_END.md
```

`FUNCIONAMIENTO_END_TO_END.md` fue creado expresamente para explicar:

- configuración
- correo
- duplicados
- extracción OpenAI
- clasificación
- Drive
- IMAP
- errores
- revisión
- cambio de año
- dry-run
- operación cotidiana
- checklist de despliegue

Commit histórico de esa documentación:

```text
da2532f Document end-to-end invoice workflow
```

---

# 18. Despliegue

El despliegue se ha realizado por SFTP a IONOS.

También existe una automatización de GitHub Actions para ejecutar el worker.

Reglas de seguridad al desplegar:

1. Nunca subir `config.php` con secretos a Git.
2. Nunca subir JSON/token/refresh token de Google Drive.
3. Nunca imprimir credenciales en logs.
4. Ejecutar migraciones antes de usar código que dependa del nuevo esquema.
5. Crear backups antes de cambios destructivos.
6. Validar health y protecciones HTTP 403 después del despliegue.
7. Ejecutar un ciclo controlado antes de dejar automatización activa.

En despliegues previos se usaron endpoints/scripts temporales para migración/diagnóstico y se eliminaron inmediatamente después. No dejar herramientas temporales expuestas.

---

# 19. Qué NO hacer al retomar

- No volver a Claude/Anthropic salvo petición explícita.
- No copiar secretos del historial.
- No procesar Gmail real simplemente porque exista una cuenta guardada; comprobar primero si está activa y si el usuario quiere usarla.
- No destruir datos de producción para repetir pruebas sintéticas.
- No cambiar la estructura anual de Drive sin entender la regla de “año en vigor sin carpeta de año”.
- No forzar una comunidad/proveedor si la validación contra maestros es dudosa.
- No borrar documentos de Drive al borrar una entidad del panel.
- No introducir campos técnicos innecesarios en la interfaz de secretaría.
- No asumir que GitHub = hosting; los cambios deben desplegarse por el mecanismo real de IONOS.

---

# 20. Secuencia recomendada para el siguiente agente

## Paso 1 — Inspección sin cambios

Ejecutar primero:

```bash
pwd
git status --short
git branch --show-current
git log --oneline -15
```

Confirmar que `123ce81` o un commit posterior está presente.

Después revisar:

```text
php-app/README.md
php-app/DEPLOYMENT.md
php-app/FUNCIONAMIENTO_END_TO_END.md
php-app/src/WebApp.php
php-app/src/Worker.php
php-app/src/OpenAIExtractor.php
php-app/src/Classifier.php
php-app/src/ImapClient.php
php-app/database/schema.sql
php-app/.github/workflows/process-invoices.yml
```

## Paso 2 — Verificar tests

Desde `php-app/`:

```bash
php tests/run.php
```

Luego lint de PHP y:

```bash
git diff --check
```

No modificar nada hasta entender cualquier fallo.

## Paso 3 — Verificar producción de solo lectura

Comprobar:

```text
https://salvest.germanmallo.com/?route=health
```

Confirmar que los directorios privados siguen bloqueados.

No ejecutar el worker ni procesar correo hasta entender el estado de las cuentas activas.

## Paso 4 — Comparar repositorio y producción

Verificar si el último commit desplegado coincide con `main`. El último estado conocido sí tenía desplegado `123ce81`, pero esto debe comprobarse.

## Paso 5 — Preguntar qué quiere continuar el usuario

El último trabajo completado fue **el rediseño visual**. No había una nueva tarea funcional pendiente explícita después de eso: el usuario pidió precisamente un handoff porque se quedó sin créditos.

Por tanto, la nueva IA debería decir qué ha verificado y preguntar cuál es el siguiente cambio deseado, en lugar de inventar una nueva funcionalidad.

---

# 21. Estado cronológico mínimo de commits importantes

No es una lista exhaustiva; sirve para comprender decisiones clave:

```text
a7122e9  migración PHP/MySQL desplegada (estado intermedio)
16f91b0  personalización real + maestros/Drive (estado intermedio)
a33690e  año en vigor sin carpeta de año
da2532f  documento end-to-end
fe2605f  intento de migración a Claude (NO mantener)
7952cef  rollback a OpenAI
602fa07  soporte Gmail/IONOS manteniendo OpenAI
f3da38b  eliminación permanente en UI
123ce81  identidad visual Salvest — último commit conocido
```

Usar `git log` para reconstruir cualquier commit omitido entre ellos.

---

# 22. Contexto histórico: prototipo Python

El proyecto comenzó como un sistema Python/Docker con:

- Gmail/IMAP
- OpenAI
- fuzzy matching
- SQLite
- deduplicación SHA-256
- validación contra 8 facturas sintéticas

En ese prototipo se consiguió una validación limpia:

```text
8/8 — 100 %
```

con umbral 92, incluyendo dos casos `unclassified`.

También se probaron buzones IONOS y se construyó una primera interfaz Flask. Todo esto sirvió para validar la lógica, pero **no es la arquitectura que debe evolucionarse ahora**. La aplicación activa es PHP/MySQL.

Si aparecen carpetas Python en el repositorio, tratarlas como legado/herramientas auxiliares salvo que la documentación actual indique expresamente que alguna sigue siendo usada (por ejemplo scripts de apoyo para Drive).

---


# 22 bis. Etapa intermedia Flask/SQLite — legado útil para interpretar el repositorio

Antes de la migración definitiva a PHP/MySQL hubo una **aplicación administrativa Flask completa**, bastante más avanzada que el prototipo inicial de clasificación. Ya no es la línea activa del producto, pero conviene conocerla porque sus archivos pueden seguir existiendo en el árbol y muchas decisiones funcionales actuales nacieron allí.

## Arquitectura de esa etapa

Existían dos procesos independientes:

- `web`: Flask + plantillas en español, servido por Gunicorn.
- `worker`: proceso IMAP/OpenAI continuo conservando el pipeline anterior.

La imagen local de esa etapa era:

```text
invoice-classifier:latest
```

Hubo también una preview efímera:

```text
http://localhost:8081
contenedor: invoice-admin-preview
```

La preview:

- no tenía worker;
- no consultaba IMAP ni OpenAI;
- utilizaba base/carpetas temporales (`tmpfs`);
- podía eliminarse sin pérdida;
- no debía considerarse producción.

## Funcionalidad que llegó a existir en Flask

Esta etapa implementó, entre otras cosas:

- Login/logout.
- Hash `scrypt`.
- Sesiones opacas SQLite.
- Cookies HttpOnly/SameSite.
- CSRF también en login.
- Rate limiting.
- Cabeceras HTTP de seguridad.
- CRUD y baja lógica de comunidades, proveedores y buzones.
- Contraseñas IMAP cifradas con Fernet y `APP_MASTER_KEY`.
- Prueba de conexión IMAP desde web y CLI.
- Alias, CUPS, contratos, referencias, CIF, dominios y servicios ampliables.
- Historial filtrable y detalle de extracción/decisión.
- Descarga/previsualización con control de acceso.
- Revisión manual y decisión manual separada de la decisión automática.
- Conservación de auditoría.
- Reprocesado persistente.
- Contexto completo del correo: remitente, Reply-To, destinatario, asunto, texto y HTML saneado.
- Soporte PDF, JPG/JPEG, PNG, TIFF y WEBP.
- Representación auditable como PDF de facturas recibidas en el cuerpo del mensaje.
- Clasificación previa determinista:
  - `invoice_candidate`
  - `needs_review`
  - `not_invoice`
- Uso de `BODY.PEEK[]` para no alterar correos antes de decidir.
- Correos claramente ajenos a facturas permanecían intactos.
- Clasificación determinista local: identificadores exactos → aliases → fuzzy.
- OpenAI no debía devolver IDs internos.
- Proveedor y servicio tenían que existir/admitirse.
- Política multidocumento y multicomunidad.
- Deduplicación con SHA-256 + UID + UIDVALIDITY.
- Lease SQLite para evitar ciclos concurrentes.
- WAL + `busy_timeout`.
- Migraciones serializadas.
- Servicios Docker separados para web/worker.
- Healthchecks.
- Ejecución como UID 10001.
- `no-new-privileges`.
- Rotación de logs.

Estas ideas son útiles para entender decisiones posteriores, pero **no deben inducir a continuar desarrollando Flask** si la aplicación PHP/MySQL actual ya las sustituyó.

## Migraciones Flask/SQLite que llegaron a existir

```text
0001_admin_schema
0002_review_fields
0003_reprocess_queue
0004_backfill_documents
0005_processing_requests
0006_seed_historical_suppliers
```

Una prueba de migración sobre copia de la base histórica produjo:

```text
attachments 3
documents 3
extractions 3
decisions 3
suppliers 3
migrations 6
```

La base operativa original no se modificó durante esa prueba.

Existía además un backup histórico:

```text
data_backup_gmail_20260803/
```

No se importaba automáticamente.

## Validación de esa etapa

La suite Flask/SQLite llegó a:

```text
pytest                         67 passed
python compileall              OK
git diff --check               OK
secret scan                    PASS
private key scan               PASS
docker compose config --quiet  OK
docker build                   OK
Gunicorn 2 workers             OK
GET /health                    {"status":"ok"}
usuario del contenedor         invoice (UID 10001)
```

Esto explica por qué en conversaciones históricas aparecen cifras de 67 pruebas o referencias a Gunicorn/Docker. **No confundirlas con la suite PHP actual de 13 pruebas conocida al cierre.**

## UX heredada de esa etapa

En Flask se tomó ya la decisión de simplificar la interfaz para personal administrativo:

- Inicio.
- Comunidades.
- Proveedores.
- Correos.
- Carpeta de destino.
- Salir.
- `Revisar` únicamente si existe una excepción real.

También se decidió que:

- el polling normal no debía mostrarse como “trabajo pendiente”;
- las vistas técnicas podían seguir existiendo para soporte pero no en navegación ordinaria;
- la configuración del correo debía ocultar host/puerto cuando se utilizase un perfil conocido;
- la carpeta de destino debía mantenerse simple, sin intentar abrir un explorador arbitrario del PC desde el navegador.

Estas decisiones de UX sí siguen siendo relevantes conceptualmente para la versión PHP.

## Archivos históricos principales de esa etapa

Si todavía aparecen en el repositorio, tratarlos como legado salvo que la documentación actual indique lo contrario:

```text
web.py
invoice_classifier/webapp.py
invoice_classifier/main.py
invoice_classifier/cli.py
invoice_classifier/admin_repository.py
invoice_classifier/migrations/
docker-compose.yml
manage.py
```


# 23. Secretos y datos sensibles

El Markdown histórico de la conversación contiene valores sensibles que fueron escritos en el chat. Este handoff los omite deliberadamente.

El siguiente agente debe:

- no buscar ni reutilizar contraseñas del historial
- usar únicamente las credenciales ya configuradas en el entorno privado o pedir valores nuevos al usuario por un canal seguro
- recomendar rotación si descubre que una credencial de producción fue expuesta
- no incluir secretos en commits, logs, respuestas o documentación

---

# 24. Resumen ejecutivo de 30 segundos

Salvest Gestiones es una aplicación PHP/MySQL desplegada en IONOS que automatiza facturas recibidas por IMAP, usa OpenAI para extraer datos, valida comunidad/proveedor contra maestros reales, archiva en Google Drive, mueve el correo a carpetas IMAP y guarda trazabilidad. Tiene 65 comunidades, 39 proveedores y 292 relaciones cargadas. La estructura de Drive mantiene el año actual directamente bajo `Doc año en Vigor/<CATEGORÍA>` y solo crea la carpeta del año cuando este se cierra. La interfaz fue simplificada para personal administrativo y acaba de recibir un rediseño visual completo Salvest. El último commit conocido es `123ce81`. OpenAI sigue activo; la migración a Claude fue revertida. El estado final reportó 13 tests verdes, PHP correcto y producción saludable.

**Primer acto del próximo agente: inspeccionar y verificar, no modificar.**
