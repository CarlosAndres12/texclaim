# Guía de usuario de texclaim

texclaim verifica si las obras que cita respaldan lo que dice su manuscrito. También verifica sus
afirmaciones sin cita, el resumen y las conclusiones frente a sus propios resultados. Lee LaTeX,
Markdown y Word, y tiene una aplicación web en español e inglés. *English version:
[GUIDE.md](GUIDE.md).* Para agentes de IA: [../AGENTS.md](../AGENTS.md).

## 1. Abrir la aplicación web

```bash
texclaim serve --open          # http://127.0.0.1:8765
```

Todo lo de esta guía se hace desde la aplicación web. No hace falta editar archivos.

La aplicación solo responde a los nombres propios de este equipo (`localhost`, `127.0.0.1`) y a
direcciones IP. Con `--host 0.0.0.0` también responde a los nombres de red del equipo (como
`miequipo.lan`); agregue cualquier otro nombre con `--allow-host NOMBRE` (o
`TEXCLAIM_ALLOW_HOSTS=a,b`). Las solicitudes que cambian algo deben venir de la propia página de
la aplicación. No hay inicio de sesión: ábrala solo a una red de confianza.

## 2. Conectar un modelo (página Configuración)

Abra **Configuración** en la barra superior. Todo lo relativo al modelo se configura allí; nunca
necesita editar un archivo. Hay cuatro opciones:

1. **Un agente de línea de comandos con sesión iniciada: sin clave de API.** Si Claude Code, Codex
   (suscripción de ChatGPT), pi o Antigravity está instalado en este computador, aparece en
   *Agentes de línea de comandos*. Opcionalmente escriba un modelo en su casilla (p. ej. `haiku`
   para Claude Code, un proveedor/modelo para pi; vacío = el modelo por defecto del agente), pulse
   **Probar** y luego **Usar por defecto**. Modelos: `cli:claude`, `cli:codex`, `cli:pi`,
   `cli:agy`, más `/modelo`, p. ej. `cli:claude/haiku`. Se cobran a su suscripción, por eso el
   costo aparece como 0 USD. Claude Code y pi se ejecutan sin ninguna herramienta, así que son la
   opción más segura.
2. **Un modelo local: sin clave de API, nada sale de su red.** En *Modelos locales*, para un
   `llama-server` de llama.cpp u Ollama: indique la URL del servidor si no es la predeterminada
   (y, para llama.cpp, su `--api-key` y cuántas solicitudes enviar a la vez), pulse **Buscar
   modelos** y luego **Probar** y **Usar por defecto** junto a un modelo (`llamacpp/<nombre>` o `local/<nombre>`,
   `ollama/<nombre>`).
3. **Una clave de API.** En *Claves de API de proveedores de modelos* (Anthropic, OpenAI, Gemini,
   Mistral, DeepSeek, Groq, OpenRouter, Azure) pegue la clave y pulse **Guardar**. Cada clave
   tiene debajo una casilla de modelo: elija o escriba el modelo de ese proveedor (p. ej.
   `claude-haiku-5-5`), pulse **Probar** y luego **Usar por defecto**. Para Azure, complete
   también el endpoint (y, si quiere, la versión de la API) y use el nombre de su despliegue como
   modelo. En *Modelo por defecto* → *Personalizado* funciona además cualquier modelo de
   [LiteLLM](https://docs.litellm.ai/docs/providers).
4. **Demo.** `demo` da veredictos ficticios para explorar la interfaz gratis.

Las claves se guardan en este computador en un archivo `.env` que solo usted puede leer. El
navegador nunca las recibe; la página solo muestra *Configurada* o *Sin configurar*.

**Fuentes (opcional).** Una clave de OpenAlex y una de Asta (Semantic Scholar) permiten encontrar
más textos completos con límites más altos. El correo de contacto lo identifica ante OpenAlex y
arXiv.

**Valores por defecto.** Idioma de las explicaciones, longitud de la afirmación y costo máximo por
ejecución. Cada proyecto puede cambiarlos.

## 3. Crear un proyecto

**Nuevo proyecto** → arrastre una carpeta, un `.zip` o archivos (`.tex` + `.bib`, `.md`, `.docx`,
`.odt`, `.rtf`, `.epub`, `.html`, `.txt`, y los PDF de las obras citadas si los tiene). Un PDF
subido solo es el documento que se verifica (necesita capa de texto). La pestaña *Página web*
descarga un artículo desde su dirección una vez y guarda una copia; se rechazan las direcciones
locales y privadas. También puede abrir una carpeta local en su lugar;
los informes se escriben junto a su manuscrito.

## 4. Configuración del proyecto

| Opción | Significado |
| --- | --- |
| Modelo | Reemplaza el modelo por defecto en este proyecto |
| Longitud de la afirmación | `auto` (el modelo decide qué cubre cada cita), 1 oración, 2 oraciones o el párrafo completo |
| Verificar afirmaciones sin cita y conclusiones | Las afirmaciones sin cita, el resumen y las conclusiones se comparan con sus propios resultados; elija secciones o deje todas sin marcar para todo el documento |
| Perfil del documento | Qué tipo de documento es: artículo académico, informe, política o cumplimiento, nota sobre un contrato, noticia, nota estadística. *Automático* lo decide una vez en la primera verificación y lo conserva. Fija las secciones de resumen y conclusiones, las afirmaciones que se verifican y los nombres de los veredictos |
| Afirmaciones que se verifican | Fuera de los artículos académicos: hechos, cifras, fechas, citas, nombres, definiciones, obligaciones, procedimientos, opiniones (todas menos las opiniones por omisión) |
| Idioma de las explicaciones | Idioma de explicaciones e informes (auto sigue al manuscrito) |
| Costo máximo | La ejecución se detiene antes de superarlo |
| No consultar fuentes ni bibliografía en internet | Usa solo los PDF que usted dio y la caché, y omite las consultas de la bibliografía. El texto se sigue enviando al modelo elegido; para que nada salga de este equipo, use un modelo local |
| Nuevas verificaciones tras sus veredictos | Cuando su veredicto o un vínculo cambia aquello en lo que se apoya una afirmación: *Volver a verificar enseguida* (predeterminado; usa el modelo, dentro del presupuesto), *Preguntar* (un botón ofrece verificarla de nuevo, con su costo) o *Nunca* |
| Verificar afirmaciones sobre figuras | Las oraciones que citan una figura, y los pies de figura, se contrastan con la imagen de la figura (activado por omisión) |
| Modelo que lee las figuras | Vacío: el modelo principal cuando lee imágenes (`cli:claude`, `cli:codex`, `cli:pi`, la mayoría de los modelos por API); `none`: desactivado |
| Documento de referencia | En el Resumen: elija un archivo del proyecto (un contrato, una política, un informe) y pulse **Comparar todo con este documento**. Cada afirmación se compara con él, y los números de cláusula, importes, fechas y términos definidos también se comparan sin modelo. *Dejar de usarlo* vuelve a la verificación normal |
| Volver a verificar cuando cambien los archivos | Solo carpetas locales: verifica de nuevo 5 segundos después de que usted (o un agente) guarde un archivo; al modelo solo van las afirmaciones cambiadas y las que se apoyan en ellas; se detiene al llegar al costo máximo |
| **Avanzado** | Evidencia (texto completo o pasajes), límites de tokens, verificaciones en paralelo, qué fuentes probar y en qué orden, límites de OpenAlex/arXiv, carpetas de PDF, macros de cita adicionales, cómo se eligen las afirmaciones sin cita, cómo se buscan los vínculos de dependencia |

Los cambios se guardan automáticamente.

## 5. Ejecutar y revisar

**Figuras.** Una oración como «La exactitud crece con la profundidad (Figura 2)» y cada pie de
figura se contrastan con la figura misma: texclaim genera la imagen de la figura (TikZ y pgfplots
con su preámbulo y sin *shell escape*, PDF, EPS, SVG, PNG/JPG, Graphviz; Mermaid solo si `mmdc`
está instalado) y la envía al modelo que lee las figuras. El hallazgo muestra la miniatura; el
filtro *Figuras* lista solo estas verificaciones. *No se puede saber* con «No se pudo generar la
figura» indica el motivo (una herramienta que falta o un error de LaTeX); «Ningún modelo lee
imágenes» significa que debe elegir un *Modelo que lee las figuras* en Configuración. Cada imagen
cuesta unos 1-2k tokens de entrada.

Pulse **Verificar ahora**. La pestaña *Ejecutar* muestra cada paso y cada veredicto en cuanto
llega. Luego:

- **Vista general**: veredictos de citas y afirmaciones internas, cobertura de fuentes, costo,
  descargas (informes HTML, Word, Markdown, JSON; todas las fuentes en `.zip`).
- **Hallazgos**: filtre y busque. Cada hallazgo muestra qué está mal, qué dice la fuente, una
  corrección sugerida y el PDF citado abierto en la página de la cita, con la cita resaltada.
  **Su revisión** marca un hallazgo como abierto, aceptado, descartado o corregido, con una nota;
  se conserva entre verificaciones mientras la oración no cambie. Los descartados salen del
  informe (*Mostrar descartadas* los vuelve a mostrar). Un punto rojo marca los hallazgos nuevos
  desde la verificación anterior.
  **Su veredicto** (encima de la revisión) registra lo que *usted* sabe: Verdadera,
  Parcialmente, Falsa, Sin respaldo, No se sabe o No aplica. En una verificación contra una obra
  citada usted elige si juzga *esta fuente* (¿respalda la oración?) o *la afirmación* misma. Su
  veredicto cuenta en lugar del del modelo, el modelo nunca lo vuelve a verificar (ni con *Volver
  a verificar todo*) y los archivos del informe se reescriben de inmediato sin llamar al modelo.
  Tras cada cambio aparece *Deshacer*. Un veredicto sobre la afirmación no oculta un problema de
  cita: una oración verdadera puede citar una fuente que no lo dice.
- **Afirmaciones**: todas las afirmaciones del documento, también las que no tienen cita y las
  filas de tablas, con el veredicto de las verificaciones y el suyo. Aquí puede poner o cambiar
  su veredicto; *Sus veredictos* los lista todos. Si reescribe una oración que tiene su
  veredicto, el veredicto la sigue solo cuando usted lo confirma: *Veredictos sobre texto
  reescrito* muestra la redacción anterior y la nueva. Un veredicto pasa solo a la nueva
  redacción si cambiaron la puntuación, las mayúsculas o una errata; si cambió una cifra, una
  negación, un cuantificador (siempre, normalmente), un modal (puede, debe) o una comparación,
  texclaim sugiere eliminarlo, porque probablemente usted corrigió la oración.
  Debajo de cada afirmación, **Se apoya en / Usada por** muestra los vínculos de dependencia
  descritos más abajo.
- **Dependencias**: un mapa de qué afirmaciones se apoyan en cuáles, coloreado por veredicto
  (vea *La pestaña Dependencias* más abajo).
- **Documento**: su manuscrito coloreado por veredicto.
- **Fuentes**: el estado de cada obra citada. Vea o descargue su PDF, o suba uno que falte.
  **Revisión de la bibliografía**, arriba, compara cada entrada `.bib` con OpenAlex, sin modelo:
  un DOI que apunta a otra obra, título, autores (cada uno y cuántos), año, revista, volumen,
  número y páginas, retractaciones y DOI que podría agregar, la misma obra con dos claves,
  preprints que ya fueron publicados y mayúsculas del título que BibTeX pasaría a minúsculas.
  Si OpenAlex no conoce una entrada, se consulta Crossref. Pulse una clave para ver la obra en la
  tabla. **Correcciones sugeridas** muestra, para cada entrada que no coincide, su valor y el
  sugerido; *Descargar corrections.bib* las guarda todas. Su archivo `.bib` nunca se modifica.
- **Grafo**: un grafo de conocimiento de secciones, afirmaciones, obras citadas y las entidades
  que mencionan. El interruptor *Dependencias* dibuja los vínculos entre afirmaciones (continuos
  si están activos, tenues si son sugeridos).

### Vínculos de dependencia

Una conclusión suele apoyarse en un resultado, y una oración del resumen a menudo repite una del
cuerpo. texclaim registra estos vínculos en tres tipos: **repite** (la misma afirmación),
**reformula** (el mismo hecho con otras palabras o cifras) y **se deduce de** (se sigue de ella;
las premisas del mismo *grupo* son alternativas y basta una). Los vínculos se proponen en cada
verificación a partir de:

- oraciones repetidas palabra por palabra;
- las citas de su propio texto que usaron las verificaciones internas;
- palabras como "por lo tanto", "therefore", "Tabla 2", un `\ref` o la misma cifra con su unidad;
- el modelo (*Vínculos de dependencia* en **Avanzado**: una llamada por cada ocho afirmaciones,
  guardada en caché por afirmación, de modo que una edición solo vuelve a preguntar por las
  afirmaciones que toca). Por defecto (*Automático*) solo se pregunta al modelo si la comprobación
  de vínculos está activada y el modelo del proyecto es un modelo medido remoto o de suscripción;
  *Gratis* nunca le pregunta. Estas peticiones cuentan dentro del costo máximo de la verificación.

**Comprobación de vínculos.** Un vínculo propuesto solo transmite veredictos después de que el
modelo lo haya comprobado *a ciegas* dos veces: cada comprobación ve solo las dos oraciones (con
los títulos de sus secciones y la oración anterior y la siguiente de cada una), no cómo se
encontró el vínculo; la segunda las ve en el orden inverso y con otra formulación de la pregunta.
Si ambas dicen que la misma oración se apoya en la otra, el panel dice *Confirmado por 2
comprobaciones separadas del modelo* (pulse para ver el motivo de cada una) y el vínculo
**transmite veredictos**. Su tipo es el más débil de las dos respuestas, de modo que una oración
solo se trata como copia exacta si ambas lo dicen. Esto ocurre solo con un modelo de la **lista de
modelos medidos** (aquellos cuya exactitud se midió; **Avanzado** los nombra, y
`cli:codex/gpt-6-luna` es uno). Con cualquier otro modelo el vínculo queda sugerido y dice *Las
comprobaciones coinciden; confirme para aplicarlo*.

Cuando las dos comprobaciones no coinciden, porque una encuentra el vínculo y la otra no, por
defecto decide una tercera (formulada de otro modo): el vínculo queda verificado si 2 de las 3
dicen que existe y ninguna dice que va en sentido contrario, y el panel dice *2 de 3
comprobaciones del modelo coinciden*. Una comprobación también puede responder que una afirmación
se apoya en la otra pero afirma más de lo que esta muestra; el vínculo dice entonces *Afirma más de
lo que muestra esta afirmación*. Es solo una nota: nunca cambia un veredicto ni es un hallazgo.

Las demás respuestas dejan el vínculo como sugerencia: *Las comprobaciones del modelo no coinciden;
decida usted*; *Las comprobaciones creen que va en sentido contrario* (con **Invertir**, que le da
la vuelta); *Sin comprobar (sin modelo, o se agotó el presupuesto)*; y *No confirmado por las
comprobaciones del modelo* cuando ninguna encuentra vínculo. Las comprobaciones también pasan por
alto vínculos reales (una oración que da varias filas de una tabla, o una conclusión que afirma más
que sus resultados), así que los vínculos que no confirmaron siguen en la lista junto a las demás
sugerencias, con borde discontinuo, y usted puede confirmarlos.

**Comprobar vínculos**, arriba en la página Afirmaciones, hace las comprobaciones ahora, en segundo
plano: primero muestra lo que hará ("Comprobar 8 vínculos con el modelo: 2 peticiones, alrededor
de 1 min, con cargo a su suscripción de Codex"), luego el progreso, con **Detener** (los vínculos
sin comprobar quedan como sugerencias). Las respuestas se guardan en caché, así que un segundo clic
no pregunta nada al modelo. Espera mientras hay una verificación en curso. Con la demo o sin modelo
no se comprueba nada y los vínculos automáticos quedan sugeridos. `--dry-run` cuenta las
comprobaciones que haría falta hacer y se pagan dentro del costo máximo de la verificación.
*Comprobación de vínculos*, *Cómo se comprueban los vínculos* (una comprobación, dos que deben
coincidir, dos con una tercera que decide si no coinciden, o tres que deben coincidir) y *Modelo de
cada comprobación* (comprobación 1, comprobación 2 y el desempate o tercera comprobación; vacío usa
el modelo del proyecto, así que puede elegir un modelo más potente para cualquiera) están en
**Avanzado**. Un modelo que no está en la lista de medidos solo sugiere los vínculos en que
coinciden sus comprobaciones. Si una versión nueva cambia la pregunta de las comprobaciones,
`--dry-run` dice cuántos vínculos se comprobarán de nuevo. Con la
comprobación desactivada deciden los detectores como antes (las oraciones repetidas y las citas de
modelos medidos son activas). La evaluación que justifica el valor predeterminado está en
`evals/deps/RESULTS.md`.

Los vínculos sugeridos (con borde discontinuo) no hacen nada hasta que usted los confirma. Cada
vínculo se describe desde la afirmación que está mirando: en **Se apoya en**, *Se basa en ella*,
*Dice lo mismo con otras palabras*, *La repite literalmente*; en **Usada por**, *Se basa en esta*,
*Dice esto con otras palabras*, *Repite esta literalmente*. En el panel puede confirmarlos,
rechazarlos, cambiar su tipo (en un vínculo sugerido solo cambia el tipo; confirmarlo es otro
clic) o añadir uno eligiendo la afirmación en la que se apoya. Un vínculo que usted rechaza no se
vuelve a sugerir, digan lo que digan las comprobaciones; *N vínculos que usted rechazó* los
muestra. Sus vínculos se guardan en `.texclaim/verdicts.json` y siguen a una oración reescrita
igual que los veredictos.

### Cuando una premisa es incorrecta

Los vínculos activos transmiten los veredictos (los sugeridos nunca). Si marca una afirmación como
**Falsa**, una conclusión que se deriva de ella queda como mucho en *Sin respaldo*, y una oración
que la repite palabra por palabra también queda *Falsa*. Una reformulación de una oración falsa
queda limitada a *Sin respaldo* (al reescribirla quizá se corrigió). Una premisa *En parte cierta*
limita lo que se apoya en ella a *En parte cierta*. Así los veredictos nunca suben: solo usted o
una nueva verificación los suben.

- Antes de guardar, al pasar el ratón por un veredicto se ve **"Afectará a 3 afirmaciones"**.
- Las afirmaciones unidas a ella solo por una sugerencia no cambian. Cuando marca una afirmación
  como Falsa, En parte cierta o Sin respaldo, la vista previa y el resultado lo dicen: *2 más
  podrían apoyarse en esta; no cambian hasta que confirme el vínculo*. **Revisar** las muestra,
  cada una con **Confirmar** (sin llamar al modelo); un vínculo confirmado transmite el veredicto
  en el acto.
- Un veredicto heredado tiene una marca rayada y una línea **¿Por qué?** como
  `L90 ← L88 ← L52 (Falsa, puesto por usted)`. El filtro *Heredados* los muestra. Deshacer lo
  restaura todo de una vez, sin llamar al modelo.
- Una afirmación con respaldo propio e independiente (una fuente citada que respalda por completo
  esa oración) conserva su veredicto, con la nota *su veredicto difiere de lo que permiten sus
  premisas*.
- **Volver a verificar N afirmaciones afectadas** (con su costo) pregunta de nuevo al modelo,
  indicándole qué premisas son falsas o débiles. Esa respuesta se guarda con esos valores de las
  premisas: si luego deshace su veredicto, vuelve el resultado original sin una nueva llamada.
- El *Tipo* de una afirmación se indica en el detalle de Afirmaciones. Los supuestos, opiniones y
  previsiones no se verifican como hechos. Las afirmaciones que se apoyan en ellos reciben una nota
  (*se apoya en un supuesto*) en lugar de un límite. Los demás tipos (resultado, definición,
  obligación, procedimiento) cambian las reglas que recibe el modelo.
- Cuando edita una oración, las afirmaciones que se apoyan en ella se verifican de nuevo con el
  texto nuevo.
- Si el manuscrito cambió desde el informe, un aviso dice cuántas afirmaciones cambiaron.

Las ejecuciones siguientes verifican solo lo que cambió. **Verificar todo de nuevo** pregunta
antes de reemplazar resultados.

### La pestaña Dependencias

**Dependencias** dibuja los vínculos entre afirmaciones como un mapa: aquello en lo que se apoya
una afirmación está encima, y lo que se apoya en ella, debajo. Cada recuadro es una afirmación (su
línea, como `L88`, y el comienzo del texto) coloreada según su veredicto; la marca aparece rayada
cuando el veredicto se hereda de una premisa, y un lápiz indica que usted lo puso. Las líneas que
transmiten veredictos son continuas; los vínculos sugeridos, y los que las comprobaciones del modelo
no confirmaron, son discontinuos y no cambian nada hasta que usted los confirme. Una línea simple
significa *Se basa en ella*, una doble *Dice lo mismo con otras palabras* y una triple *La repite
literalmente*. Las afirmaciones que se apoyan unas en otras en círculo llevan una flecha circular
roja, y el vínculo que cierra el círculo se dibuja por un lado.

- Haga clic en una afirmación para resaltar toda su cadena: todo aquello en lo que se apoya, paso
  a paso, y todo lo que se apoya en ella. El resto se atenúa. El panel de la derecha muestra la
  afirmación, su veredicto y de dónde viene, la línea **¿Por qué?**, su veredicto (con Deshacer) y
  el panel **Se apoya en / Usada por**, donde confirma, rechaza o invierte vínculos. El mapa se
  vuelve a dibujar en el acto, sin llamar al modelo.
- *Afirmaciones con vínculos* (por defecto) o *Todas*; *Solo cadenas con problemas* deja las
  afirmaciones falsas, en parte ciertas, sin respaldo o heredadas, con sus cadenas; *Vínculos que
  rechazó* los muestra también (punteados). La búsqueda marca las afirmaciones que coinciden; Intro
  salta a la siguiente.
- Arrastre para moverse y use la rueda para acercar; los botones de la esquina acercan, alejan y
  ajustan el mapa a la vista. Con una afirmación enfocada, ↑ va a aquello en lo que se apoya, ↓ a lo
  que se apoya en ella, ← → por la fila, y Escape quita la selección.
- Si aún no hay vínculos, la pestaña lo dice: ejecute una verificación o añada un vínculo en el
  panel Se apoya en / Usada por de una afirmación. **Comprobar vínculos** está arriba, como en la
  página Afirmaciones.

### Enlaces, notas al pie y comprobaciones del documento

Fuera de los artículos académicos, un documento sin bibliografía también tiene fuentes: sus
enlaces y sus notas al pie de fuente («Fuente: ...», una URL, un DOI, una nota breve con un año o
un nombre de archivo) se convierten en citas. Los enlaces a archivos del proyecto se leen como
fuentes, con el ancla (`auditoria.pdf#page=4`, `contrato.md#clausula-7-2`) como lugar donde
buscar. Las páginas web enlazadas solo se descargan en artículos de prensa, salvo que active la
descarga (`--fetch-links`, o `web_fetch` en la API de configuración del proyecto); se descargan
con las mismas protecciones que una página web como manuscrito y, en prensa, se archivan.
«Según X» se anota en la afirmación.

El Resumen muestra las **comprobaciones del documento**, hechas sin modelo: una cláusula o un
artículo que no existe en el documento de referencia, un término en mayúscula que la fuente no
define, un importe o una fecha que no aparece en la fuente (ni se calcula con sus importes, plazos
y fechas), una variación que no cuadra con sus dos valores («bajó 0,8 puntos, de 12,4 % a
11,8 %»), una fecha que no se deduce del plazo indicado y enlaces rotos. También figuran en los
informes y no cambian los veredictos.

**Manuscrito en Word con comentarios** (Resumen → Descargas, o
`texclaim export ARTICULO --format docx-comments`) escribe una copia en Word del manuscrito con un
comentario en cada hallazgo abierto y cada comprobación del documento. Su archivo no se modifica.

### Una carpeta de documentos

Cuando la evidencia es una carpeta de archivos (una auditoría, políticas, correos,
transcripciones de reuniones, hojas de cálculo, presentaciones), adjúntela en **Configuración →
Carpetas de documentos**: escriba la ruta de la carpeta (una carpeta de este equipo o una
subcarpeta del proyecto) y pulse **Adjuntar**. Elija su privacidad:

- **Pública**: cualquier modelo puede leer pasajes. Antes de que lo haga un modelo alojado,
  texclaim le avisa.
- **Confidencial**: solo los *proveedores permitidos* pueden leerla (por defecto, modelos locales
  y la demo; las CLI de agentes cuentan como alojadas), en todas las peticiones de texclaim, y no
  se descargan páginas web enlazadas.

Codex y Antigravity no pueden desactivar sus herramientas, así que nunca leen pasajes de las
carpetas salvo que active *Permitir que Codex o Antigravity lean pasajes de las carpetas*.

**Fuentes → Carpeta de documentos** muestra cada carpeta, dónde está su índice (texclaim guarda
allí el texto extraído de los documentos; *texclaim corpus forget* lo borra), cuántos documentos
se leyeron y un aviso cuando alguno no se pudo leer (los PDF escaneados y las imágenes necesitan
OCR antes). *Indexar las carpetas* las lee ahora con un contador de progreso; una verificación
también lo hace, y después solo se leen los archivos nuevos o cambiados.

Cada afirmación sin cita se contrasta con los mejores pasajes de hasta seis documentos. Las
fuentes citadas que están en la carpeta (por DOI, nombre de archivo o título) se leen de ella;
cuando varios documentos coinciden igual de bien, elija el correcto en el panel. Los documentos
sustituidos se dejan fuera: `auditoria-2023-final.pdf` sustituye a `auditoria-2023-borrador.pdf`,
la versión 2 a la versión 1, y una enmienda prevalece sobre el contrato que modifica. Si texclaim
se equivocó, corrija la fecha de un documento o use **Preferir** o **Excluir**; la siguiente
verificación usa su elección, y las verificaciones que citaron un documento excluido o cambiado
se marcan como *la evidencia cambió*.

El botón del ojo muestra **qué respalda o contradice un documento**. Las citas indican de qué
archivo, página, diapositiva, celda u hora de la grabación proceden. Una afirmación que las
carpetas no resuelven queda como *No encontrada* con el motivo "no está en la carpeta"; no cuenta
como fallo salvo que lo pida (`--fail-on not_in_corpus`). **Resumen → Descargas → Matriz de
evidencia** da una fila por cita: afirmación, veredicto, documento, ubicación, cita, revisor y
fecha, para Excel o en CSV.

En la línea de comandos: `texclaim check memo/ --corpus evidencias/`, `texclaim corpus
index|status|search|forget CARPETA`, `texclaim doc list|show|set`, `texclaim export memo/ --format

### Tablas

Fuera de los artículos académicos, las hojas de cálculo y las tablas estadísticas (archivos CSV,
TSV, XLSX, ODS y PC-Axis `.px`, como los que publica el INE y otros institutos de estadística) se
leen como tablas allí donde aparezcan: en una carpeta de documentos, como fuente enlazada, como
documento de referencia, y las tablas de su propio documento cuando una frase se refiere a una
(«como muestra la Tabla 1»).

Para cada afirmación con un número, el modelo copia sus cifras en una ficha breve (qué se mide,
dónde, cuándo, el valor y su unidad, y si es una variación, una diferencia, una variación en
puntos porcentuales o un cociente). Después texclaim busca la celda por su cuenta: lee igual
`11,2` que `11.2`, los separadores de miles, `%` y `€`, «miles» y «millones» en los títulos, y
compara las etiquetas sin tener en cuenta tildes, mayúsculas, códigos («01 Andalucía») ni
abreviaturas habituales, en español y en inglés. Admite el redondeo de la afirmación (15,8
coincide con 15,75) y calcula variaciones, diferencias, puntos porcentuales y cocientes.

Cuando encaja exactamente una celda, el veredicto se decide en ese momento, sin preguntar al
modelo: *Verdadero* o *Falso*, con el archivo, la hoja y la celda (por ejemplo `Hoja1!C12`) y el
cálculo. Un error típico que detecta es una variación en puntos porcentuales escrita como
porcentaje. Cuando encajan varias filas, decide el modelo con esas filas delante; cuando no
encaja ninguna, la tabla se revisa como texto, igual que cualquier otro documento. El hallazgo
muestra un recuadro **Búsqueda en tabla** con cada cifra, sus celdas y si coinciden. Para
desactivarlo, ponga `[tables] enabled = false` en el `.texclaim/config.toml` del proyecto.
matrix`.

### Citas y atribuciones

Las noticias, los informes y las actas citan a personas y nombran sus fuentes («según el informe
anual del ayuntamiento», «dijo Reyes»). texclaim encuentra ambas y las compara con lo que tiene el
proyecto: los documentos enlazados, una carpeta de documentos y las **transcripciones** de
entrevistas, ruedas de prensa o reuniones de esa carpeta (`.vtt`, `.srt` o texto con etiquetas
de hablante como `[00:02:09] BECKER: ...`).

**Citas.** Una cita son las palabras entre comillas (“ ”, « », ‘ ’, " ") con la persona que las
dijo, nombrada junto a ellas («dijo Ferrer», «Reyes said», «según Ana Ruiz») o, para «dijo» sin
nombre y «el concejal dijo», la última persona nombrada. Se admiten citas parciales, palabras
entre corchetes (`[El sistema]`) y puntos suspensivos (`…`). Cada cita se compara palabra por
palabra con los turnos de esa persona en las transcripciones:

| Lo que muestran las transcripciones | Resultado |
| --- | --- |
| Las palabras, dichas por esa persona | *Verdadero*, sin consultar al modelo |
| Las palabras, dichas por otra persona | *Falso* (lo dijo otra persona), sin consultar al modelo |
| Las palabras, bajo una etiqueta sin nombre («Speaker 3») | *No se puede saber* hasta que ponga nombre a la etiqueta |
| Casi las palabras (una palabra cambiada, añadida o que falta) | decide el modelo con las diferencias: *Falso* (cita alterada) si cambia el sentido |
| Las palabras, pero su frase dice otra cosa («Los críticos lo llaman un capricho, pero…») | decide el modelo con la frase completa: *Falso* (fuera de contexto) si es así |
| La cita está en otro idioma que la transcripción | el modelo la comprueba como traducción |
| La persona habla en las transcripciones pero nunca dice esto | *No encontrado* (no está en las transcripciones) |

El hallazgo muestra la transcripción, la marca de tiempo (por ejemplo `00:02:09`) y las líneas de
alrededor.

**Atribuciones.** «Según X» se asocia a una fuente: una página o documento enlazado (por su
título, su fecha y las palabras de la frase), un documento de la carpeta (por organismo, fecha,
título o indicador) o un hablante de las transcripciones. La afirmación se comprueba entonces con
esa fuente; si la fuente no lo dice, el resultado es *No encontrado* (mal atribuida). Si ninguna
fuente encaja, la afirmación se comprueba como antes y la atribución aparece como sin fuente; si
dos encajan igual de bien, es un empate.

**Fuentes → Atribuciones y citas** muestra cada atribución con la fuente asociada, cada cita con
dónde se dijo y los hablantes de las transcripciones. Elija la fuente de un empate (o de una
asociación incorrecta, o *Sin fuente*) y escriba el nombre que corresponde a una etiqueta como
«Speaker 3». Sus elecciones se guardan en `.texclaim/verdicts.json` y se usan desde la próxima
comprobación para todas las afirmaciones con la misma atribución. Esas elecciones son suyas;
texclaim nunca las toma por usted.

### Varios documentos en un proyecto

Algunos proyectos no son un documento sino varios: las páginas de un sitio web, un conjunto de
políticas, una serie de informes o capítulos en archivos separados. Abra la carpeta (o suba los
archivos) y texclaim verá que contiene varios documentos: el proyecto verifica entonces **cada
documento como un manuscrito**, y los demás documentos son su carpeta de evidencia. También
puede activarlo o desactivarlo en **Configuración → Documentos** (*Verificar todos los documentos*).

- Cada afirmación se verifica con su propio documento, como siempre, y con los **mejores pasajes
  de los otros documentos** (nunca su texto completo, así que el coste crece con los pasajes, no
  con el número de documentos). Una afirmación de la que ningún otro documento habla no cuesta
  ninguna llamada más, y "no está en los otros documentos" nunca es un hallazgo.
- Las **contradicciones entre documentos** se encuentran sin modelo: dos afirmaciones de
  documentos distintos sobre lo mismo que dan valores diferentes ("Damos servicio a 1,2 millones
  de clientes" en una página y "1,5 millones de clientes" en otra). Las que nombran años
  distintos no se comparan. Aparecen arriba en **Hallazgos**, con los dos lugares; nunca cambian
  un veredicto.
- **Los enlaces pueden cruzar documentos**: una afirmación que repite o se apoya en otra de otra
  página ("Como los costes bajaron un 40 %, según nuestro informe anual, …") se enlaza con ella,
  y si esa afirmación es falsa el veredicto se propaga por el enlace como cualquier otro (cuando
  el enlace está activo: confirmado por usted o verificado por las comprobaciones ciegas).
  **Dependencias → Solo entre documentos** muestra estos enlaces.
- **Vista general → Documentos** lista cada documento con sus afirmaciones, hallazgos y
  contradicciones; pulse uno para ver solo sus hallazgos. **Hallazgos** y **Afirmaciones** tienen
  un filtro por documento.
- El informe tiene una tabla de **Documentos**, una sección de **Contradicciones entre
  documentos**, y agrupa cada lista de hallazgos por documento.

Las claves de las afirmaciones no cambian si solo un documento las contiene. Una oración copiada
palabra por palabra en un documento posterior lleva la marca de ese documento en su clave
(`K-3fa9c2e1b0@a1b2c3`). Las figuras y las tablas del propio manuscrito todavía no se verifican en
un proyecto con varios documentos.

Desde la línea de órdenes: `texclaim check sitio/ --all` (se recuerda para el proyecto) o
`--document ARCHIVO` (repetible, o un patrón como `"paginas/*.md"`); `texclaim documents sitio/`
muestra los documentos y `texclaim documents sitio/ --clear` vuelve a un solo manuscrito.
`--dry-run` muestra las verificaciones por documento y el coste estimado. `examples/multi_en`
tiene cuatro páginas del sitio de una empresa de aguas con una contradicción, una página que
repite mal una cifra de otra y una tarifa que se apoya en un resumen falso.

### Un plan para corregir los problemas

La pestaña **Plan de corrección** (también *Crear un plan para corregirlos* en el Resumen, o `texclaim fix-plan ARTICULO`) escribe dos archivos en la
carpeta del proyecto: `texclaim_fix_problems.json`, cada problema abierto (todas las
comprobaciones de una oración juntas, con lo que está mal, lo que dice la fuente, la reescritura
sugerida, el archivo de la fuente y una pregunta redactada para usted), y `texclaim_fix_plan.md`,
un prompt para que un agente de IA (Claude Code, Codex, pi…) los corrija todos. Al agente se le
indica que le pregunte antes de cada cambio, con una sola decisión por pregunta, la oración
citada, opciones con letra que muestran la redacción nueva exacta y una recomendación; que nunca
invente fuentes; que pruebe cada reescritura con un agente *ciego* que solo ve la oración nueva y
su fuente; que vuelva a revisar con `texclaim check` (tras una estimación con `--dry-run` que
usted aprueba); y que lleve un registro en `texclaim_fix_log.md`. Los hallazgos descartados o
corregidos no se incluyen.

Un modelo potente redacta el orden de trabajo y las preguntas (una llamada; por defecto
`cli:claude/opus`). Cámbielo en el panel, en el ajuste del proyecto *Modelo que redacta los planes
de corrección*, con `TEXCLAIM_FIX_MODEL` o con `texclaim fix-plan ARTICULO --model M` (la lista incluye cada
modelo de sus herramientas de agente, p. ej. `cli:codex/gpt-6.2-astra`; al lado, el esfuerzo de
razonamiento, de bajo a máximo, alto por defecto: `--effort`, `TEXCLAIM_FIX_EFFORT`);
`--no-model` (*Sin modelo*) usa las preguntas que texclaim redacta a partir del informe. La pestaña muestra los problemas con
sus preguntas, el prompt (*Copiar prompt*) y los comandos, cada uno con un botón para copiarlo: ir
a la carpeta, crear el plan, iniciar su agente con él (`claude "$(cat texclaim_fix_plan.md)"`,
`codex ...`, `pi ...`), volver a verificar, leer los resultados y deshacer una revisión o un
veredicto. Vuelva a ejecutar `texclaim fix-plan` después de una
revisión para ver lo que sigue abierto.

Cada plan se guarda también en `.texclaim/fixplans/`. La tarjeta **Historial de planes** los
muestra con la fecha, el modelo y una barra de cuántos problemas de ese plan están resueltos ahora
(por una verificación posterior o por sus revisiones). Haga clic en uno para ver sus problemas,
cada uno marcado *Resuelto* o aún abierto, su prompt, y para descargarlo o borrarlo. En la línea
de comandos: `texclaim fix-plan ARTICULO --history` y `texclaim fix-plan ARTICULO --show ID`.

## 6. Veredictos

| Veredicto | Significado |
| --- | --- |
| Respaldada | La fuente afirma o implica directamente lo dicho |
| Parcialmente respaldada | La idea central se sostiene, pero se exagera, redondea o amplía |
| Contradicha | La fuente (o sus propios resultados) dicen algo distinto |
| No encontrada | Se leyó toda la fuente y no trata la afirmación |
| No verificable | El texto disponible no permite decidir (sin PDF, solo resumen, una medición primaria) |

Con el perfil de **cumplimiento** los mismos veredictos se llaman Conforme, Parcial, No conforme,
Brecha (sin evidencia), No se puede saber y N/A; con **contrato**: Exacta, Exagerada, Errónea, No
está en el contrato. Las opiniones y previsiones verificadas se responden como No verificable.

Fuera de los artículos académicos, un hecho que el cuerpo de un documento afirma una sola vez (una
cláusula de una política, una cifra del cuerpo de un informe, una línea de una página web) es la
propia evidencia del documento: cuando nada más en el documento lo repite ni lo contradice, su
comprobación interna se responde como No verificable, no como No encontrada, y no es un hallazgo.
El resumen, las conclusiones principales y las conclusiones se siguen comprobando con el cuerpo, y
una frase del cuerpo que contradice otra parte sigue siendo Contradicha.

Sus veredictos se guardan en `.texclaim/verdicts.json`, que `texclaim clean` conserva y que
puede incluir en el control de versiones con el artículo (el historial va a
`verdicts.log.jsonl`, que no se incluye). Configure `TEXCLAIM_REVIEWER` (en Configuración o con
`texclaim config set`) para firmarlos. Su revisión (*Aceptado*, *Descartado*…) es aparte:
descartar un hallazgo no cambia ningún veredicto. Para encontrar lo que revisó, active **Revisadas
por usted** en Hallazgos (vuelva a ponerla en *Abierta* para deshacerlo); el filtro **Sus
veredictos** de Afirmaciones lista sus veredictos (*Quitar* quita uno).

## 7. Equivalentes en línea de comandos

```bash
texclaim config show | set NOMBRE=VALOR | set NOMBRE_SECRETO | unset NOMBRE | test [--model M] [--openalex] [--asta]
texclaim check ARTICULO [--model M] [--claim-scope auto|sentence|two|paragraph] [--internal-section S] [--dry-run]
texclaim export ARTICULO --format html|docx|pdf|docx-comments
texclaim fix-plan ARTICULO [--model M] [--effort high] [--no-model]  # prompt + problemas
texclaim fix-plan ARTICULO --history | --show ID   # planes anteriores y cuánto está resuelto
texclaim check ARTICULO --against contrato.pdf [--fetch-links|--no-fetch-links]
texclaim check ARTICULO --profile compliance [--claim-types number,obligation] [--main politica.pdf|https://...]
texclaim profile ARTICULO [academic|report|compliance|contract|news|statistics]
texclaim check SITIO --all | --document ARCHIVO ...           # varios documentos, cada uno un manuscrito
texclaim documents SITIO [all|ARCHIVO ...] [--clear] [--json]  # ver o fijar los documentos
texclaim claims ARTICULO [--mine] [--flagged] [--json]         # claves K-..., veredictos, texto reescrito
texclaim verdict K-3fa9c2e1b0|L88|main.tex:88 true|partly|false|not-supported|cant-tell|not-applicable|clear ARTICULO \
    [--source CLAVEBIB] [--note "por qué"] [--evidence informe.pdf#4]
texclaim reanchor K-anterior confirm|attach|delete ARTICULO [--to K-nueva]
texclaim links list ARTICULO [--claim L88] [--status active|suggested|rejected] [--json]
texclaim links add|confirm|reject|clear DEPENDIENTE PREMISA ARTICULO [--kind derives|restates|repeats] [--group A]
texclaim links kind DEPENDIENTE PREMISA restates ARTICULO     # solo el tipo; un vínculo sugerido sigue sugerido
texclaim links reverse DEPENDIENTE PREMISA ARTICULO           # invierte un vínculo (lo rechaza y añade el contrario)
texclaim links detect ARTICULO [--llm]
texclaim links verify ARTICULO [--model MODELO] [--checks 2] [--models M1,M2,M3] [--no-tiebreak]
texclaim cascade explain L90 ARTICULO [--json]               # por qué una afirmación tiene su veredicto
texclaim cascade preview L52 false ARTICULO                  # qué cambiaría (no se guarda nada)
texclaim kind L52 assumption ARTICULO                        # fact, result, assumption, definition, opinion, forecast, obligation, procedure, clear
texclaim check ARTICULO --recheck cascaded                   # verifica de nuevo lo que se apoya en premisas que cambiaron
texclaim check ARTICULO --watch                              # verifica de nuevo 5 s después de cada guardado (Ctrl+C para parar)
texclaim attribution list ARTICULO [--json]                 # atribuciones, citas, hablantes
texclaim attribution map "el ayuntamiento" key:lnk-ab12cd --paper ARTICULO   # o doc:fuentes/x.pdf, speaker:NOMBRE, none; sin destino, olvida
texclaim attribution speaker fuentes/rueda.txt "Speaker 3" "Ana Ruiz" --paper ARTICULO
texclaim sources export ARTICULO
texclaim doctor
```

## 8. Privacidad

Las oraciones del manuscrito y los pasajes de las fuentes se envían al modelo que elija: un agente
de línea de comandos, la API de un proveedor o un modelo local (Ollama, llama.cpp). Para trabajos
confidenciales use un modelo local. *No consultar fuentes ni bibliografía en internet*
(`--offline`) solo detiene las consultas de fuentes y bibliografía; no mantiene su texto en este
equipo.

Una carpeta de documentos marcada como **Confidencial** solo la leen los modelos de *Proveedores
permitidos* (por defecto, modelos locales), y texclaim no descarga entonces ninguna página web
enlazada. El índice de la carpeta en la caché de texclaim contiene el texto extraído de los
documentos; bórrelo con `texclaim corpus forget CARPETA`.
