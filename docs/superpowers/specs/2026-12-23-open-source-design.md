# JobOffers open source: diseño

## Intención
Publicar el proyecto como muestra de trabajo de AI engineer y que cualquier persona pueda usarlo en su ordenador: instalar, escribir `joboffers`, dar CV y LinkedIn, responder unas preguntas y conectar su IA.

## Objetivos
1. **Instalación:** `uv tool install git+https://github.com/APCarlosIA/jobradar` y `joboffers` desde cualquier carpeta. Los datos van a la carpeta de usuario. Desde un checkout se conservan las rutas actuales.
2. **Primer arranque en la web:** sin perfil, la app lleva a la página de perfil (CV, LinkedIn en PDF exportado o texto, preguntas) y a la conexión de la IA, con botón de prueba.
3. **IA:** Gemini, Groq, Antigravity CLI (suscripción de Google), cualquier API compatible con OpenAI y modelos locales (Ollama, LM Studio). El proveedor elegido es el único que recibe el perfil; un nombre desconocido es un error, nunca un cambio silencioso a Gemini.
4. **Cualquier puesto:** prefiltro y consultas salen de los puestos, tecnologías y ciudades de la persona. Las reglas de IA se conservan para quien busca IA.
5. **Publicación:** licencia MIT, README nuevo y documentación interna depurada.

## Fuera de alcance
PyPI, app de escritorio, inicio de sesión de Claude o ChatGPT, scraping de LinkedIn, mercados fuera de España/UE.

## Restricciones
- Servidor solo en `127.0.0.1`. Claves en local con permisos 600, nunca devueltas al HTML.
- Sin dependencias nuevas: el proveedor compatible con OpenAI usa `httpx`.
- `*.db-wal` y `*.db-shm` ignorados en git y fuera de los paquetes.
- No se tocan el perfil ni la base de datos reales del autor al probar.

## Enfoques
- **Asistente en la web (elegido):** la página de perfil ya cubre casi todo.
- **Asistente en el terminal:** duplicaría formularios y validación, y pegar un CV es incómodo.

## Suscripciones
Las condiciones de Antigravity permiten su CLI en modo headless. Anthropic no permite a terceros enrutar peticiones con planes Pro/Max y OpenAI recomienda clave de API para uso programático: ambos van por API.

## Prueba de cierre
Construir el wheel, instalarlo con un HOME temporal, arrancar desde otra carpeta, completar el alta como Data Engineer y puntuar contra un servidor falso compatible con OpenAI.
