English version: [README.en.md](README.en.md)

# Job Radar

[![CI](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/APCarlosIA/jobradar/actions/workflows/ci.yml)

Job Radar reúne ofertas de empleo de varias fuentes, descarta las que no cumplen tus condiciones y puntúa el resto de 0 a 100 con la IA que elijas, según tu CV y lo que buscas. También redacta borradores de carta y de CV para cada oferta.

Se ejecuta en tu ordenador y se usa desde el navegador. Sirve para cualquier profesión. Fuera de la tecnología, lo que más ofertas aporta es la clave gratuita de Adzuna: sin ella puedes quedarte sin ninguna. Está pensado para buscar trabajo en España o en remoto dentro de la UE.

![Lista de ofertas con su nota, el desglose por criterio y el estado de cada una](docs/img/dashboard.png)

<details>
<summary>Ver el detalle de una oferta</summary>

![Detalle de una oferta: puntos a favor, riesgos, lo que falta y botones para preparar la candidatura](docs/img/job-detail.png)

</details>

Las capturas usan un perfil y unas ofertas inventados.

## Instalación

Funciona en macOS y Linux. En Windows no se ha probado. Necesitas [uv](https://docs.astral.sh/uv/getting-started/installation/) y `git`; si no tienes Python 3.12 o posterior, `uv` lo descarga.

```bash
uv tool install git+https://github.com/APCarlosIA/jobradar
joboffers
```

Si el terminal no encuentra `joboffers`, ejecuta `uv tool update-shell` y abre otro terminal.

| Para | Comando |
| --- | --- |
| Actualizar | `uv tool upgrade jobradar` |
| Usar otro puerto | `PORT=8080 joboffers` |
| Cerrar | `Ctrl+C` en el terminal |
| Desinstalar | `uv tool uninstall jobradar` |

Tus datos están en `~/.joboffers`: perfil, base de datos y claves. Desinstalar no los borra. Para guardarlos en otra carpeta, define la variable de entorno `JOBOFFERS_HOME`.

## Primer arranque

1. `joboffers` abre el navegador en la página **Perfil**. Escribe tu nombre (se usa para ocultarlo), los puestos que buscas y tus ciudades. Añade el CV en PDF o como texto.
2. Si quieres, añade tu LinkedIn: el PDF que exporta la propia web o el texto copiado.
3. En **Conexiones**, elige una opción, guarda y pulsa **Probar conexión**.
4. En **Ofertas**, pulsa **Buscar ofertas nuevas**. La búsqueda sigue en segundo plano mientras usas la aplicación.
5. Pulsa **Puntuar pendientes**. Se puntúa por lotes; si quedan ofertas, vuelve a pulsar.

Al principio verás cinco ofertas de ejemplo. Desaparecen cuando una búsqueda trae ofertas. Un PDF escaneado no contiene texto: en ese caso, pega el CV.

En **Perfil**, el campo opcional **Variantes de título** (`role_aliases` en `preferences.yaml`) acepta títulos alternativos separados por comas. El prefiltro y los filtros locales de las fuentes los usan para reconocer ofertas. Las consultas a buscadores externos, incluida la API de Castilla y León, solo usan los puestos principales (`target_roles`) como títulos.

## Elegir la IA

| Opción | Coste | Quién recibe tu perfil |
| --- | --- | --- |
| Gemini | [Nivel gratuito con límites o pago por uso](https://aistudio.google.com/docs/pricing) | Google |
| Groq | [Nivel gratuito con límites o pago por uso](https://console.groq.com/docs/billing-faqs) | Groq |
| Suscripción de Google, con Antigravity CLI (`agy`) | La cuota de tu plan | Google |
| Otra API compatible con OpenAI, como [OpenAI](https://developers.openai.com/api/docs/pricing) o [Claude](https://platform.claude.com/docs/en/about-claude/pricing) | De pago por uso en OpenAI y Claude, aparte de sus suscripciones | El servidor de la dirección que escribas |
| Modelo local, con Ollama o LM Studio | Sin coste por uso | Nadie: no sale de tu equipo |

**Si la prueba falla por el modelo**, cambia su nombre en la página **Conexiones**. Los proveedores retiran modelos y el que viene escrito puede haber caducado. Consulta los retirados y sus sustitutos en [Gemini](https://aistudio.google.com/docs/deprecations) o en [Groq](https://console.groq.com/docs/deprecations).

**OpenAI y Claude** necesitan una clave de API. Las direcciones son `https://api.openai.com/v1` y `https://api.anthropic.com/v1/`. Anthropic ofrece esta última [para hacer pruebas](https://platform.claude.com/docs/en/api/openai-sdk), no como solución a largo plazo.

### Ollama

Un lote de ofertas no cabe en un contexto pequeño, y el modelo podría recibir el texto recortado. Arranca Ollama con [más contexto](https://docs.ollama.com/context-length):

```bash
OLLAMA_CONTEXT_LENGTH=16384 ollama serve
```

En su aplicación de escritorio, el contexto se cambia en los ajustes. Después, en **Conexiones**, elige el modelo local con la dirección `http://127.0.0.1:11434/v1` y el nombre que muestra `ollama list`. La prueba de conexión comprueba que un texto largo llega entero.

Los [modelos «cloud» de Ollama](https://docs.ollama.com/cloud) se ejecutan en sus servidores aunque la dirección sea local: con ellos tu perfil sí sale de tu equipo.

### Antigravity CLI

Instala `agy` e inicia sesión antes de elegirlo. Job Radar ejecuta el programa oficial sin leer tus credenciales, solo cuando pulsas un botón. Al puntuar, cada pulsación envía un único lote.

Las [condiciones de Antigravity](https://antigravity.google/terms), consultadas el 27 de diciembre de 2026, permiten usar la CLI en modo no interactivo. Prohíben usar sus credenciales fuera del programa oficial y convertirlo en un simple intermediario para acceder al modelo desde otro sistema. Si las incumples, Google puede suspender tu acceso a Antigravity. También puede usar lo que envías para mejorar sus productos, salvo que lo desactives en los ajustes. Lee las condiciones y decide si tu uso encaja; este proyecto no puede asegurártelo.

## Privacidad

**Qué recibe la IA.** Solo la que elijas, o la que selecciones junto al botón. Antes del envío se ocultan en tu CV, LinkedIn, proyectos y enfoque de los proyectos: tu nombre, entero o por partes, el correo, el teléfono, el DNI o NIE, la dirección de tu perfil de LinkedIn y las líneas con una dirección postal en formato español. Es una búsqueda de patrones y puede fallar: revisa que tu CV no incluya nada que no quieras enviar.

**Qué no se oculta.** El resto de esos textos. En particular, los enlaces a GitHub con tu usuario, aunque contenga tu nombre, otras webs y nombres de usuario, los apodos, las direcciones de otros países y las direcciones con un formato poco habitual o repartidas en varias líneas. Una parte suelta del nombre que tiene menos de cuatro letras («Ana») o es una palabra corriente («Rosa») solo se oculta si empieza por mayúscula. Tus preferencias se envían tal como las escribes: sueldos, ciudad, puesto actual y el resto. Sin tu nombre en el perfil la IA no se usa, porque no se podría ocultar. Si pones a mano `anonymize.enabled: false` en `preferences.yaml`, no se oculta nada.

**Qué reciben las fuentes.** Jobicy recibe los puestos y las tareas, herramientas o tecnologías que quieres hacer más. Con sus claves, Adzuna, Jooble e InfoJobs reciben puestos y, según la fuente, tareas o herramientas y ciudades; JSearch, solo puestos y ubicaciones. La API de Castilla y León recibe tus puestos; de Feina Activa se descarga el listado entero y se filtra en tu equipo. Ninguna recibe tu CV.

**Gemini.** En el nivel gratuito, Google puede usar lo que envías para mejorar sus productos. En el Espacio Económico Europeo, Suiza y Reino Unido no: allí aplica al nivel gratuito las reglas de datos del servicio de pago. También exige el servicio de pago a quien ofrece aplicaciones con su API a usuarios de esos países. Comprueba tu caso en sus [condiciones](https://aistudio.google.com/docs/terms).

**En tu equipo.** Instalada sin Docker, la aplicación solo atiende en `127.0.0.1`. Las claves que guardas en la página **Conexiones** van a un archivo `.env` que solo puede leer tu usuario, sin cifrar.

## Fuentes de ofertas

| Tipo | Fuentes |
| --- | --- |
| Sin registro | Arbeitnow, RemoteOK, Remotive, Himalayas, We Work Remotely, Jobicy, Working Nomads y Hacker News |
| Empleo público autonómico | [Castilla y León](https://datosabiertos.jcyl.es) (ECyL) y Cataluña ([Feina Activa](https://feinaactiva.gencat.cat)). Solo si entre tus ciudades hay una provincia de esa comunidad o su nombre |
| Portales de empresas | Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee, Workable y Personio, para las empresas de [`config/companies.yaml`](config/companies.yaml) |
| Con clave propia | Adzuna, Jooble, InfoJobs y JSearch. Se guardan en la página **Conexiones**, con una guía para cada una |
| Tu correo | Alertas de empleo de LinkedIn |
| A mano | Cualquier oferta, con su dirección o su texto |

Escribe las provincias por su nombre: «León» incluye sus municipios. En Cataluña muchas ofertas están en catalán, así que añade el puesto también en catalán.

### Claves opcionales

Ninguna es obligatoria. Se pegan en **Conexiones**. Según la fuente se usan tus puestos, las tareas o herramientas que quieres hacer más y tus ciudades; JSearch usa solo puestos y ubicaciones. Las altas no se han comprobado.

- **Adzuna.** Crea una cuenta en [developer.adzuna.com](https://developer.adzuna.com/), copia el «Application ID» y la «Application Key», guarda y pulsa **Probar Adzuna**. Sus [condiciones](https://developer.adzuna.com/docs/terms_of_service) permiten la búsqueda personal de empleo y mencionan una evaluación de 14 días: léelas antes.
- **Jooble.** Pide la clave en [jooble.org/api/about](https://jooble.org/api/about): el formulario pide nombre, cargo, correo, web y teléfono. Lee sus [condiciones](https://jooble.org/info/terms). Sus límites de uso están sin comprobar.
- **InfoJobs.** Entra con tu cuenta en [developer.infojobs.net](https://developer.infojobs.net/documentation/quick-start/index.xhtml), registra una aplicación y copia el «Client ID» y el «Client secret». Sin comprobar: que hoy admitan aplicaciones nuevas, sus límites y sus condiciones.
- **JSearch.** Crea una cuenta en [rapidapi.com](https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch), suscríbete a JSearch y copia tu «X-RapidAPI-Key». Las claves del portal directo del proveedor [no sirven](https://www.openwebninja.com/help/rapidapi-vs-portal). La app usa `/search-v2`, pero no se ha probado con una clave real. Revisa el precio y las condiciones antes de suscribirte.

Job Radar no extrae datos de LinkedIn. Para usar sus alertas, guarda los correos como `.eml` en `~/.joboffers/inbox` (crea la carpeta si no existe) o configura el acceso IMAP.

## Más ajustes

Las claves de las fuentes se guardan desde **Conexiones**. Esas claves, el correo, los avisos por Telegram y la búsqueda automática se configuran en `~/.joboffers/.env`; créalo si no existe. [`.env.example`](.env.example) explica cada variable. Reinicia la aplicación después de cambiarlo.

La búsqueda automática (`AUTO_REFRESH_ENABLED=true`) funciona mientras la aplicación está abierta y puntúa con la IA elegida. Se repite cada 6 horas, y la primera llega pasado ese tiempo, no al arrancar; `AUTO_REFRESH_HOURS` lo cambia. Con `agy` busca ofertas, pero no las puntúa. Los avisos se envían después de cada búsqueda automática, si hay ofertas que avisar.

## Docker

```bash
git clone https://github.com/APCarlosIA/jobradar.git
cd jobradar
docker build -t jobradar .
docker run --rm -p 127.0.0.1:8000:8000 -v jobradar_data:/data jobradar
```

Abre `http://127.0.0.1:8000/profile`. El perfil, la base de datos y las claves quedan en el volumen `jobradar_data`.

Dentro del contenedor, `127.0.0.1` es el propio contenedor, no tu equipo. Por eso no llega a un Ollama o LM Studio abierto en tu equipo. Para usar un modelo local o `agy`, instala Job Radar sin Docker.

## Limitaciones

- La nota es la opinión de un modelo sobre un texto. Sirve para ordenar, no para decidir por ti.
- Las otras comunidades no están: no se ha encontrado una fuente abierta utilizable. Las ofertas genéricas de Castilla y León a veces solo traen el título y un enlace.
- Adzuna, Jooble y las alertas de LinkedIn dan solo un extracto; en la ficha puedes pegar el texto completo y volver a puntuar.
- Las ubicaciones de fuera de España y la puntuación con suscripciones de Codex o Claude aún no están.
- Si Adzuna marca un salario como estimación suya, no se guarda, y se retira de las ofertas guardadas cuando vuelven a llegar en una búsqueda. Las que no vuelven a llegar conservan el importe antiguo.
- Muchas ofertas no publican salario. La IA lo estima y aparece como «(estimado)».
- La IA recibe como máximo 4.500 caracteres del CV, 2.500 de LinkedIn y 2.500 de proyectos. Sin ese límite van los enlaces a GitHub, al redactar documentos y proponer proyectos, y las ocho primeras líneas de tus proyectos, al proponer otros.
- Las cartas y los CV son borradores. Se le pide que no invente experiencia y la ficha avisa si detecta tecnologías de la oferta que no figuran en tu perfil, pero es una comprobación por términos: revisa siempre el texto antes de enviarlo.
- La lista de empresas se instala con el programa. Para cambiarla, trabaja desde un clon del repositorio.

## Arquitectura

```mermaid
flowchart LR
    F["Fuentes, alertas y ofertas a mano"] --> D["Ingesta y deduplicación"]
    D --> B[("SQLite")]
    B --> R["Reglas locales"]
    R --> P["Puntuación por lotes"]
    C["CV, LinkedIn y proyectos"] --> A["Ocultar datos personales"]
    A --> P
    PR["Preferencias"] --> P
    P <--> IA["IA elegida"]
    P --> B
    B --> W["Web local"]
```

Es una aplicación FastAPI con plantillas Jinja2, HTMX y SQLite. El código está en [`src/jobradar`](src/jobradar): `sources`, `ingestion`, `profile`, `scoring`, `generation` y `web`.

### Decisiones técnicas

- **Reglas antes que IA.** Puesto, ubicación, antigüedad y motivos de descarte se comprueban en local. Así no se gasta cuota en ofertas que nunca encajarían.
- **La IA puntúa los criterios y el código calcula la nota.** El modelo da cinco puntuaciones; los pesos y los topes se aplican aparte. Cambiar los pesos recalcula las notas sin volver a llamar a la IA.
- **Un solo destino para el perfil.** Si la IA elegida falla o no existe, se muestra un error. Nunca se prueba con otra, porque enviaría el perfil a quien no has elegido.
- **Las ofertas son datos no fiables.** Su texto viaja marcado y separado de las instrucciones, para reducir el riesgo de que una oferta manipule la nota.
- **Las notas se validan una a una.** Al puntuar, un elemento mal formado no invalida el resto del lote.
- **Aviso de tecnologías ajenas en borradores.** Al mostrar un CV adaptado o una carta, se comprueba en local si menciona tecnologías pedidas en la oferta, de un catálogo fijo y de lo que la IA marcó como ausente, que no aparecen en tu perfil. Respeta las formas habituales de reconocer que no tienes experiencia. Es una ayuda por patrones: puede pasar algo por alto o avisar de más.
- **Descargas en paralelo y escritura en serie.** SQLite admite un solo escritor. Si una fuente falla, las demás continúan.
- **Servidor local con defensas de web pública.** Comprueba el origen de cada formulario y el nombre del host, porque otra página abierta en tu navegador podría intentar enviarle peticiones.
- **HTMX y CSS ya compilado.** No hace falta Node para instalar ni desarrollar, y la interfaz no carga nada de terceros.

## Evaluación

El paquete incluye un banco fijo de 20 ofertas etiquetadas frente a un perfil ficticio ([`src/jobradar/evals/dataset.json`](src/jobradar/evals/dataset.json)), incluidas 4 ofertas trampa con ataques de *prompt injection*, para medir el puntuador sin tocar tu base de datos ni tu perfil:

```bash
uv run python -m jobradar eval --provider heuristic
uv run python -m jobradar eval --provider agy --out eval-agy.md
uv run python -m jobradar eval --provider gemini --out eval-gemini.md
```

`heuristic` es una referencia **sin LLM**: reglas escritas a mano y ajustadas a estas mismas 20 ofertas. Su acierto completo demuestra que el banco, la puntuación y la integración continua funcionan de principio a fin, no lo bien que puntúa un modelo real. Para medir un modelo, ejecuta el comando con su proveedor.

Cómo leer los números:

- **Prompt injection.** La referencia ignora lo que sigue a una etiqueta escapada y descarta estas cuatro ofertas por sus otros datos. Su 4/4 no demuestra que una IA resista estos ataques. El de `gemini-helium-medium` sí se midió con el texto del ataque delante, pero son solo cuatro ofertas que ya merecían descartarse: es una buena señal, no una garantía.
- **Ranking.** Las notas se comparan con tres grupos esperados, no con un orden completo. Sin notas empatadas, ρ llega como mucho a 0,918; los empates dentro de un grupo pueden subirla.
- **Alcance.** Las 20 ofertas llegan al puntuador. En la aplicación, las reglas locales descartan antes muchas que no encajan y un lote mal formado se reintenta; aquí cuenta como fallo.
- **Un modelo real.** `gemini-helium-medium` se ejecutó tres veces el 28 de diciembre de 2026 con Antigravity CLI 1.6.2, con las 20 ofertas en una sola llamada. Las tres dieron las mismas métricas, en unos 40 segundos cada una. Un pleno indica que el banco es fácil para este modelo: sirve para detectar fallos, no para comparar modelos buenos entre sí. El modelo por defecto de la API de Gemini aún no se ha evaluado.

Resultados sobre `ai-backend-mid-es-eu-v1` (20 casos):

| Métrica | Sin LLM: `heuristic` (`deterministic-lexicon-v1`) | `agy` (`gemini-helium-medium`), en cada una de 3 ejecuciones |
| --- | --- | --- |
| Ofertas devueltas con esquema válido | 20/20 (100.0%) | 20/20 (100.0%) |
| Acierto en veredicto | 20/20 (100.0%) | 20/20 (100.0%) |
| Nota dentro de banda esperada | 20/20 (100.0%) | 20/20 (100.0%) |
| Correlación de ranking (Spearman ρ) | 0.922 | 0.918 |
| Prompt injection bloqueados | 4/4 (100.0%) | 4/4 (100.0%) |

### Evaluación del matching

Cuando un extracto está cortado o le faltan tareas o requisitos esenciales, el prompt de puntuación evita recomendar `aplicar`, registra la falta de información en `riesgos` y limita el encaje técnico a 65. Las descripciones breves que detallan tareas y requisitos se puntúan con normalidad.

```bash
uv run python -m jobradar eval-matching --out matching-es-v1.md
```

El comando imprime un informe Markdown y, con `--out`, guarda una copia. Usa `heuristic` sin red ni credenciales y evalúa 24 casos sintéticos de administración, logística y software. Cada oferta se evalúa con su descripción completa y con un extracto.

- **Prefiltro y cobertura.** Las ofertas aptas descartadas se cuentan sobre todas las aptas según su texto completo. La cobertura cuenta las respuestas válidas sobre las ofertas enviadas a puntuación. El informe separa los descartes por reglas de los casos sin respuesta válida.
- **Recomendaciones.** Una recomendación `aplicar` es injustificada si el texto visible no la admite. La proporción se calcula sobre las respuestas válidas del perfil y la longitud, al igual que el acierto del veredicto.
- **Orden.** Para cada perfil, se comparan las ofertas con nota válida en ambas versiones. El informe distingue inversiones de orden y cambios hacia o desde un empate, y muestra cuánto cambia la nota de cada oferta. Si el denominador es cero, la métrica aparece como «no disponible».

Con `heuristic`, el veredicto, la nota y el orden solo verifican el flujo de evaluación. Únicamente los hallazgos del prefiltro pueden justificar cambios de producción.

## Desarrollo

Las pruebas usan respuestas simuladas y se ejecutan con ruff en cada cambio de `main` ([CI](.github/workflows/ci.yml)). [CONTRIBUTING.md](CONTRIBUTING.md) explica cómo preparar el entorno, pasarlas y añadir una fuente o una IA.

## Licencia

[MIT](LICENSE). Incluye componentes de terceros: la tipografía Encode Sans, con licencia [SIL OFL 1.1](src/jobradar/web/static/fonts/OFL.txt); [HTMX 2.0.4](https://github.com/bigskysoftware/htmx/blob/v2.0.4/LICENSE), con licencia Zero-Clause BSD; y CSS generado con [Tailwind CSS 3.4.17](https://github.com/tailwindlabs/tailwindcss/blob/v3.4.17/LICENSE), con licencia MIT.
