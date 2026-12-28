# Job Radar para cualquier oficio

Estado: pendiente de aprobación. Fecha: 2026-12-28.

## Para qué

Que un podólogo o un administrativo instale Job Radar, lo configure desde la web y vea ofertas de su oficio en España.

Medido el 2026-12-28 (con Madrid como ciudad): las fuentes sin registro dan 0 ofertas para podólogo y para administrativo. Adzuna, con clave gratuita, deja pasar el filtro a 1 y 38. Las otras 6 de podólogo eran de otras ciudades (5) o de otro puesto (1): el filtro funciona.

## Objetivos

1. Poner la clave de Adzuna desde la web, con una guía paso a paso.
2. Si la lista queda vacía, explicar por qué.
3. Textos visibles válidos para cualquier oficio.
4. Carencias que propongan formación o prácticas, no solo proyectos.
5. Cumplir las condiciones de Adzuna en lo que se muestra.
6. Ofertas de los servicios públicos de empleo de las comunidades que tengan API.
7. Saber de qué es cada puesto sin salir de la app.
8. Guías para Jooble, InfoJobs y JSearch.

## Fuera de alcance

- Extraer las páginas web de las ofertas de Adzuna, Jooble o LinkedIn.

## Después, con diseño propio

1. **Países distintos de España:** parejas de ciudad y país, sin cambiar el país de residencia.
2. **Suscripciones de Codex y Claude:** con aviso de consumo de cuota y sin tocar credenciales.

## Enfoques considerados

| Enfoque | A favor | En contra |
|---|---|---|
| **Clave gratuita de Adzuna (elegido, junto con las fuentes regionales)** | Ya programada, cubre España y cualquier oficio | Cada persona se registra; descripciones cortas |
| Añadir datos regionales (elegido) | Sin registro | Solo sirve en esas comunidades |
| Solo sin registro | Sin fricción | No sirve para cualquier oficio |

## Cambios

### 1. Clave de Adzuna desde la web

- La página **IA** gana un bloque «Ofertas: Adzuna» con los campos ID y clave, y pasa a llamarse **Conexiones** (propuesta: cambia menú, mensajes y README).
- Guardado con el mismo mecanismo atómico del `.env` que usa la IA (`web/ai_settings.py`). La clave nunca se vuelve a mostrar.
- Botón «Probar»: una sola consulta. Los errores se muestran sin la URL, que lleva la clave.
- Guía breve en la propia página y en el README: crear cuenta en developer.adzuna.com, copiar ID y clave, pegar, probar.

### 2. Explicar una lista vacía

Cuando **Ofertas** quede vacía sin que la persona haya filtrado, mostrar la causa y el enlace para arreglarla:

- falta la clave (las fuentes sin clave son casi todas de tecnología),
- la modalidad admite híbrido o presencial y no hay ciudad (sin ciudad solo pasan las remotas), o
- se descartaron N ofertas, con los motivos más repetidos (`prefilter_reason`).

### 3. Fuentes remotas sin el límite de programación

- We Work Remotely: leer el feed general **además** del de programación. Sustituirlo no sirve: hoy solo conservaba 1 de 25 ofertas de programación.
- Working Nomads: quitar el filtro de la fuente y que decida el prefiltro.
- Remotive: sin cambios. Con y sin categoría devolvió las mismas 10 ofertas.

### 4. Textos neutros

| Ahora | Después |
|---|---|
| Encaje técnico | Encaje con tu experiencia |
| Producto | Empresa y futuro |
| Tecnologías que quieres usar más / evitar | Tareas o herramientas que quieres hacer más / evitar |
| «N tecnologías detectadas» | Solo la lista de coincidencias, sin recuento (el detector es casi todo tech) |
| Proyectos y GitHub | Proyectos, prácticas y formación |
| Puesto, empresa o tecnología | Puesto, empresa o palabra clave |
| Carencias: «Pide proyectos», «3 proyectos», «Con:» | «Pide propuestas», «3 propuestas», «Herramientas:» |

Las etiquetas de los criterios están en `routes.py` y en `profile.html`; cambian en los dos.

Las claves internas (`encaje_tecnico`, `codigo_agentes`, `want_more`) no cambian: los textos no requieren migración. La instrucción de puntuar solo gana el resumen del apartado 9; las notas ya puestas no se recalculan (apartado 9).

### 5. Carencias

La instrucción que genera propuestas pide actividades propias del oficio: proyecto, curso, certificación o práctica. No debe inventar nombres de cursos, enlaces ni requisitos de titulación; si algo exige una titulación, lo dice y pide comprobarlo. El formato guardado no cambia.

### 6. Condiciones de Adzuna

Leídas el 2026-12-28 en developer.adzuna.com/docs/terms_of_service.

- **Etiqueta:** la palabra «Adzuna», de al menos 116×23 px y enlazada a adzuna.es, en cada anuncio mostrado: lista, ficha y avisos (en Telegram, texto con enlace). Sin cargar nada externo.
- **Salarios estimados:** la respuesta trae `salary_is_predicted`. Cuando lo marque, no se guarda ese salario; así no se publica una estimación de Adzuna, que exige otra etiqueta. Comprobar el valor del campo con datos reales.
- **Ofertas cerradas:** exigen refrescar «con regularidad» y retirar las cerradas, sin plazo. No podemos saber si una se ha cerrado. Se mantiene el límite de 30 días de la lista y la ficha dice «comprueba que sigue abierta». Cumple solo en parte.
- **Cifras derivadas:** publicarlas exige licencia. El informe de mercado exportado lo avisa.
- **Descripciones:** solo el extracto que da la API; las completas exigen licencia.

### 7. Descripciones cortas

Adzuna da unos 500 caracteres. La ficha avisa: «Nota con poca información: abre la oferta original».

### 8. Fuentes públicas regionales

Probadas el 2026-12-28. Ofertas de los últimos 30 días que pasan el filtro de puesto de la app.

| Comunidad | Estado | Ofertas | Administrativo | Licencia |
|---|---|---|---|---|
| Castilla y León | Entra. API con búsqueda por texto | 466 | 13 | CC BY 4.0 |
| Cataluña (Feina Activa) | Entra | 1.734 | 43 (100 con «administratiu») | Licencia abierta de la Generalitat |
| Murcia | Fuera: redirige a la app a una protección contra robots | 115 | 5 | Permite reutilizar |
| Euskadi (Lanbide) | Fuera: el servidor cierra la conexión | - | - | CC BY 4.0 |
| Galicia | Fuera: la única descarga da error 404 | - | - | CC BY-SA 4.0 |
| Canarias | Fuera: solo un buscador web | - | - | - |

Las dos que entran exigen citar la fuente; Cataluña, además, la fecha de actualización.

En el resto no se encontraron ofertas privadas en el catálogo de datos.gob.es; no demuestra que no existan.

- Solo se consulta una comunidad si la persona tiene una ubicación en ella.
- El conjunto de datos no se guarda. Castilla y León se consulta filtrando por puesto y fecha. En Cataluña no se ha encontrado un filtro documentado: el listado se descarga (7 MB), se filtra y se descarta.
- Solo quedan en el ordenador las ofertas que coinciden, como las de cualquier fuente.
- Cada oferta se identifica por su número, porque la empresa falta o es genérica y la clave actual podría fusionar ofertas distintas.
- La ficha cita la fuente, la fecha de la oferta y la de consulta, y enlaza la original. Cataluña no da una fecha de actualización del listado: esa condición se cumple de forma aproximada.
- **Ubicación:** la oferta se guarda como «municipio, provincia, España». Una tabla corta relaciona cada provincia de estas comunidades con sus nombres (Girona/Gerona). Quien escriba la provincia ve las ofertas de todos sus municipios. Un municipio solo coincide consigo mismo y no activa la fuente: la pantalla pide añadir la provincia.
- **Catalán:** con una ubicación en Cataluña, la app sugiere añadir el puesto también en catalán.
- La protección de Murcia no se esquiva haciéndose pasar por un navegador.

### 9. Saber de qué es el puesto

- SmartRecruiters: pedir el texto a su API pública de detalle, solo de ofertas nuevas que pasen puesto y ubicación.
- Adzuna, Jooble y LinkedIn: un campo para pegar el texto en la ficha y puntuar con él.
- La IA añade «De qué va el puesto» en dos o tres líneas al puntuar. Se guarda en una columna nueva y gasta unos pocos tokens más por oferta. No se cambia `PROMPT_VERSION`: las notas ya puestas se conservan, sin resumen hasta que se repuntúen.

### 10. Guías de Jooble, InfoJobs y JSearch

- En **Conexiones** y en el README: dónde registrarse, qué copiar, límites y condiciones; campos para pegar la clave (propuesta).
- Antes de escribirlas: comprobar si JSearch sigue funcionando por RapidAPI (su web remite a otro portal) y si InfoJobs admite registros.

## Comprobación

- Una prueba por cada cambio de lógica: guardado de la clave, causas de la lista vacía, fuentes remotas, salarios estimados, fuentes regionales y detalle de SmartRecruiters.
- Recorrido real con un perfil ficticio de administrativo: configurar, buscar, puntuar y abrir Carencias.
- `README.md`, `README.en.md` y las dos capturas actualizados.

## Riesgos y límites

- Podología puede seguir dando muy pocas ofertas: hoy fue 1.
- Feina Activa publica en catalán o castellano: un puesto escrito solo en castellano pierde la mayoría de ofertas.
- **Plazo de prueba:** las condiciones permiten la «búsqueda personal de empleo», pero también hablan de una evaluación de 14 días cuyos datos no sirven para trabajo continuado sin licencia. No está claro si ese plazo afecta al uso personal. La guía debe decirlo y remitir a las condiciones; conviene preguntar a Adzuna.
- Las condiciones no dicen nada sobre enviar el texto de una oferta a una IA.
- No se ha medido cuánto empeora la nota con descripciones cortas.
- El aviso de tecnologías inventadas en cartas y CV usa un catálogo tech: en otros oficios protege menos. Revisar siempre el borrador.

## A criterio de quien lo programe

Diseño visual del bloque de Adzuna, del aviso y de la etiqueta, siguiendo el estilo actual.
