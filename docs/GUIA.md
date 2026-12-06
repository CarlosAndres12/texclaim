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
   modelos** y luego **Probar** y **Usar por defecto** junto a un modelo (`llamacpp/<nombre>`,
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
y los PDF de las obras citadas si los tiene). También puede abrir una carpeta local en su lugar;
los informes se escriben junto a su manuscrito.

## 4. Configuración del proyecto

| Opción | Significado |
| --- | --- |
| Modelo | Reemplaza el modelo por defecto en este proyecto |
| Longitud de la afirmación | `auto` (el modelo decide qué cubre cada cita), 1 oración, 2 oraciones o el párrafo completo |
| Verificar afirmaciones sin cita y conclusiones | Las afirmaciones sin cita, el resumen y las conclusiones se comparan con sus propios resultados; elija secciones o deje todas sin marcar para todo el documento |
| Idioma de las explicaciones | Idioma de explicaciones e informes (auto sigue al manuscrito) |
| Costo máximo | La ejecución se detiene antes de superarlo |
| Sin conexión | Usa solo los PDF que usted dio y la caché |
| Nuevas verificaciones tras sus veredictos | Cuando su veredicto o un vínculo cambia aquello en lo que se apoya una afirmación: *Preguntar* (un botón ofrece verificarla de nuevo, con su costo), *Volver a verificar enseguida* o *Nunca* |
| Verificar afirmaciones sobre figuras | Las oraciones que citan una figura, y los pies de figura, se contrastan con la imagen de la figura (activado por omisión) |
| Modelo que lee las figuras | Vacío: el modelo principal cuando lee imágenes (`cli:claude`, `cli:codex`, `cli:pi`, la mayoría de los modelos por API); `none`: desactivado |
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
las premisas del mismo *grupo* son alternativas y basta una). Los vínculos se buscan en cada
verificación sin llamadas extra al modelo:

- oraciones repetidas palabra por palabra (activos);
- las citas de su propio texto que usaron las verificaciones internas (activos si el modelo es uno
  cuya exactitud medida es del 85 % o más, como `cli:claude`, Claude Haiku o Codex; sugeridos si
  no);
- palabras como "por lo tanto", "therefore", "Tabla 2", un `\ref` o la misma cifra con su unidad
  (siempre sugeridos).

En **Avanzado**, *Vínculos de dependencia* también puede preguntar al modelo (una llamada por cada
ocho afirmaciones, guardada en caché) o desactivar la búsqueda. Los vínculos sugeridos (con borde
discontinuo) no hacen nada hasta que usted los confirma. En el panel puede confirmarlos,
rechazarlos, cambiar su tipo o añadir uno eligiendo la afirmación en la que se apoya. Un vínculo
rechazado no se vuelve a sugerir. Sus vínculos se guardan en `.texclaim/verdicts.json` y siguen a
una oración reescrita igual que los veredictos.

### Cuando una premisa es incorrecta

Los vínculos activos transmiten los veredictos (los sugeridos nunca). Si marca una afirmación como
**Falsa**, una conclusión que se deriva de ella queda como mucho en *Sin respaldo*, y una oración
que la repite palabra por palabra también queda *Falsa*. Una reformulación de una oración falsa
queda limitada a *Sin respaldo* (al reescribirla quizá se corrigió). Una premisa *En parte cierta*
limita lo que se apoya en ella a *En parte cierta*. Así los veredictos nunca suben: solo usted o
una nueva verificación los suben.

- Antes de guardar, al pasar el ratón por un veredicto se ve **"Afectará a 3 afirmaciones"**.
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

## 6. Veredictos

| Veredicto | Significado |
| --- | --- |
| Respaldada | La fuente afirma o implica directamente lo dicho |
| Parcialmente respaldada | La idea central se sostiene, pero se exagera, redondea o amplía |
| Contradicha | La fuente (o sus propios resultados) dicen algo distinto |
| No encontrada | Se leyó toda la fuente y no trata la afirmación |
| No verificable | El texto disponible no permite decidir (sin PDF, solo resumen, una medición primaria) |

Sus veredictos se guardan en `.texclaim/verdicts.json`, que `texclaim clean` conserva y que
puede incluir en el control de versiones con el artículo (el historial va a
`verdicts.log.jsonl`, que no se incluye). Configure `TEXCLAIM_REVIEWER` (en Configuración o con
`texclaim config set`) para firmarlos. Su revisión (*Aceptado*, *Descartado*…) es aparte:
descartar un hallazgo no cambia ningún veredicto.

## 7. Equivalentes en línea de comandos

```bash
texclaim config show | set NOMBRE=VALOR | set NOMBRE_SECRETO | unset NOMBRE | test [--model M] [--openalex] [--asta]
texclaim check ARTICULO [--model M] [--claim-scope auto|sentence|two|paragraph] [--internal-section S] [--dry-run]
texclaim export ARTICULO --format html|docx
texclaim claims ARTICULO [--mine] [--flagged] [--json]         # claves K-..., veredictos, texto reescrito
texclaim verdict K-3fa9c2e1b0|L88|main.tex:88 true|partly|false|not-supported|cant-tell|not-applicable|clear ARTICULO \
    [--source CLAVEBIB] [--note "por qué"] [--evidence informe.pdf#4]
texclaim reanchor K-anterior confirm|attach|delete ARTICULO [--to K-nueva]
texclaim links list ARTICULO [--claim L88] [--status active|suggested|rejected] [--json]
texclaim links add|confirm|reject|clear DEPENDIENTE PREMISA ARTICULO [--kind derives|restates|repeats] [--group A]
texclaim links detect ARTICULO [--llm]
texclaim cascade explain L90 ARTICULO [--json]               # por qué una afirmación tiene su veredicto
texclaim cascade preview L52 false ARTICULO                  # qué cambiaría (no se guarda nada)
texclaim kind L52 assumption ARTICULO                        # fact, result, assumption, definition, opinion, forecast, obligation, procedure, clear
texclaim check ARTICULO --recheck cascaded                   # verifica de nuevo lo que se apoya en premisas que cambiaron
texclaim check ARTICULO --watch                              # verifica de nuevo 5 s después de cada guardado (Ctrl+C para parar)
texclaim sources export ARTICULO
texclaim doctor
```

## 8. Privacidad

Las oraciones del manuscrito y los pasajes de las fuentes se envían al modelo que elija: un agente
de línea de comandos, la API de un proveedor o un modelo local (Ollama, llama.cpp). Para trabajos
confidenciales use un modelo local.
