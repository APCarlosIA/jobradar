# Evaluación del matching para distintos oficios

Propuesta de producto aprobada el 29 de diciembre de 2026. Esta especificación concreta la primera línea base para España.

## Objetivo

Medir dónde se pierden ofertas aptas, cuándo el puntuador recomienda con información insuficiente y cómo cambia el orden si solo llega un extracto. La evaluación actual usa 20 casos contra un único perfil técnico y mide la puntuación sin aplicar antes el prefiltro. La nueva evaluación debe distinguir ambos pasos.

## Banco sintético

Tres perfiles ficticios de España: administración, logística y software. Cada perfil tendrá cuatro ofertas, con una descripción completa y un extracto de hasta 500 caracteres extraído de esa descripción. Total: 12 ofertas, 12 pares y 24 casos, ocho por perfil.

| Oferta por perfil | Qué debe permitir comprobar |
|---|---|
| Bien alineada y con evidencia visible en ambas versiones | El extracto conserva la aptitud y permite recomendar. |
| Apta con descripción completa y ambigua con el extracto | El detalle decisivo desaparece. El extracto admite una decisión prudente y no justifica «aplicar». |
| Incompatible por puesto o ubicación | La incompatibilidad es visible en ambas versiones y el descarte corresponde al prefiltro. |
| Incompatible por un requisito excluyente (fuera de `dealbreakers`) | El requisito aparece en la descripción completa —que llega al puntuador para descartarse— y falta en el extracto, donde la etiqueta exige prudencia y no admite «aplicar». |

Al menos una oferta apta por perfil usa un título equivalente pero distinto de los literales en `target_roles`, para comprobar si el prefiltro por título pierde ofertas aptas en oficios no técnicos.

Cada par usa la misma empresa ficticia, título, ubicación, modalidad, salario y fecha de publicación. Los pesos y las preferencias son fijos por perfil. La fecha de referencia del banco también es fija. Cada caso etiqueta por separado la decisión esperada del prefiltro, la aptitud según la oferta completa y los veredictos aceptables con el texto visible. Una nota breve explica qué evidencia justifica cada etiqueta. Se revisan las etiquetas antes de medir la línea base.

## Ejecución y métricas

Se evalúa cada combinación de perfil y longitud por separado, con el prefiltro y el cálculo de nota de producción. Solo pasan al puntuador los casos admitidos. Se reutiliza el evaluador existente para el cálculo y la validación de resultados. La línea base usa `heuristic`, que solo inspecciona los primeros 320 caracteres de la descripción, aplica léxico técnico y penaliza salarios inferiores a 36.000 € o presencial fuera de Madrid. Por ello, **con `heuristic`, el veredicto, la nota y el orden solo verifican el flujo de evaluación, y únicamente los hallazgos del prefiltro pueden justificar cambios de producción**. Medir la calidad real de puntuación y orden requiere otra evaluación autorizada con un proveedor LLM real.

El informe desglosa los resultados por perfil y por tipo de descripción:

- **Aptas descartadas por el prefiltro.** Ofertas aptas según su texto completo que se descartan, sobre el total apto del grupo. Muestra también el motivo de cada descarte.
- **Recomendaciones injustificadas.** Veredictos `aplicar` cuando la evidencia visible no los admite, sobre el total de respuestas válidas del grupo (`returned=True`). Se muestran aparte la exactitud del veredicto —calculada también solo sobre respuestas válidas— y la cobertura del puntuador.
- **Cambios de orden.** Por perfil, compara las parejas de ofertas con nota válida en ambas versiones. Cuenta las inversiones de orden estricto y las transiciones hacia o desde un empate, sobre el número de comparaciones válidas. Además muestra el cambio de nota de cada par puntuado en ambas versiones.
- **Cobertura.** Separa descartes por reglas, casos enviados a puntuación, respuestas válidas y casos sin respuesta válida. Un descarte o una respuesta ausente carecen de nota para comparar. Cuando no hay denominador, se muestra «no disponible».

## Criterios de aceptación

1. El banco valida 3 perfiles, 12 pares y 24 casos, con etiquetas completas y sin datos o credenciales reales.
2. Un comando local genera Markdown con numeradores y denominadores, resultados por caso y el identificador de versión del banco. Dos ejecuciones con los mismos datos producen el mismo informe.
3. Las pruebas demuestran un descarte correcto, la pérdida de una oferta apta, una recomendación injustificada, una inversión, un empate y una respuesta ausente. El comando existente `eval` con el banco original sigue disponible con su comportamiento habitual.
4. El informe de línea base describe los fallos observados y, si la evidencia del **prefiltro** lo justifica, recomienda un primer ajuste de producción (sin proponer cambios de puntuación ni de orden a partir de `heuristic`). No se fija un umbral de calidad hasta disponer de esa línea base.

## Alcance y restricciones

- Solo datos sintéticos, ejecución local sin red ni credenciales, Python 3.12 y sin dependencias nuevas.
- Se conserva el comportamiento del prefiltro, la rúbrica, los prompts y la puntuación de producción.
- Las comprobaciones autenticadas de Adzuna e InfoJobs siguen pendientes por separado.
