# Ghostty Session Logger (macOS)

[English](README.md) | [简体中文](README.zh-CN.md) | **Español**

*Traducido del README en inglés; si hay diferencias, prevalece la versión en inglés.*

Registra cada sesión interactiva de Ghostty (zsh). Dos partes con una única tarea cada una:

| Parte | Única tarea |
| --- | --- |
| `ghostty-session-log.zsh` | Escribe el flujo de terminal **sin procesar** (todas las secuencias de control) en `~/ghostty-logs/ghostty_<time>_<pid>.raw.log`, y mantiene ese registro sin procesar en modo solo añadir mientras la sesión se ejecuta. |
| `ghostty-log.py` | Un demonio en segundo plano (agente de launchd) para todas las sesiones: sigue cada registro sin procesar en solo lectura y escribe junto a él una copia sin secuencias de control `…_<pid>.txt`, en vivo mientras la sesión se ejecuta. Nunca modifica el registro sin procesar. |

No hay protección contra bucles de lectura: una sesión puede leer su propio registro
sin procesar o de texto. No ejecutes `cat` sobre un registro sin procesar en un
terminal en uso: reproduce secuencias de escape y se vuelve a grabar. Usa el `.txt`
para leer.

## Requisitos

macOS, Ghostty, zsh, `script(1)`, python3 (`pyte` y `wcwidth` vienen incluidos en `vendor/`).

## Instalar / desinstalar

```sh
./install.sh              # instala o actualiza: añade un bloque a ~/.zshrc (se hace copia de seguridad) y reinicia el demonio
./install.sh --uninstall  # detiene el demonio, elimina el bloque y ~/ghostty-session-log; los registros se conservan
```

Luego abre una nueva ventana de Ghostty. Vuelve a ejecutar `./install.sh` después de
actualizar los archivos (por ejemplo, tras `git pull`): copia los archivos y reinicia
el demonio en ejecución, así que no hace falta reiniciarlo por separado.

## El demonio

`install.sh` escribe `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
y lo inicia; launchd lo mantiene en ejecución y lo reinicia tras un fallo o al iniciar sesión.

- Cada `*.raw.log` es una tarea. Se renderiza desde el principio y se sigue mientras
  la sesión está viva, así que las sesiones que se abren y cierran en menos de un segundo,
  o mientras el demonio estaba detenido, se renderizan en cuanto vuelve a mirar.
- El demonio duerme en kqueue: solo se despierta cuando una sesión escribe, cuando
  termina el proceso de una sesión o cuando aparece un archivo en `~/ghostty-logs`,
  así que las sesiones inactivas no consumen CPU.
- Cada `.txt` guarda su estado en un atributo extendido (`xattr -l archivo` muestra
  `com.ghostty-session-log.done`): `rendering` mientras se escribe y, cuando la sesión
  termina, el tamaño y la fecha de modificación del registro sin procesar.
- Un `.txt` marcado como done nunca se reescribe, así que puedes editarlo. Un `.txt`
  sin marca también se deja intacto: los editores que guardan reemplazando el archivo
  pierden la marca, así que un `.txt` sin marca significa que lo editaste. Un `.txt`
  que sigue marcado como `rendering` (el demonio se detuvo a mitad de renderizado) se
  renderiza de nuevo desde el principio. Borra un `.txt` para volver a generarlo desde
  el byte 0: una sesión activa se reconstruye de inmediato y una terminada en el
  siguiente escaneo (ver abajo).
- El ancho del terminal se guarda en el propio registro sin procesar, como atributo
  extendido `com.ghostty-session-log.cols` (lo escribe el shell con `zsetattr` de zsh;
  puedes verlo con `xattr -l archivo`). No hay un archivo aparte y viaja con el registro
  cuando lo mueves (o lo copias con `cp -p` o el Finder). Los registros sin ese atributo
  se renderizan a 200 columnas. Los archivos `.cols` sueltos de versiones anteriores ya
  no se crean ni se migran; el ancho se lee de este atributo.

### Registros sin procesar en modo solo añadir

Mientras una sesión se graba, su propio shell zsh marca el registro sin procesar como
solo añadir (`chflags uappnd`, que `ls -lO` muestra como `uappnd`). La grabación sigue
creciendo, pero `rm`, `mv` (también al mover a la papelera) y el truncado
(`: > archivo`) fallan con «Operation not permitted». La lectura no se ve afectada.
Solo se bloquean los registros sin procesar; los `.txt` se pueden borrar y editar
libremente.

El bloqueo pertenece al shell que graba, no al demonio. Lo pone el zsh interno al
arrancar (después de que `script` haya abierto el registro sin procesar, así que no
afecta a su truncado al abrir) y lo quita un hook `zshexit` al salir normalmente. El
demonio ya no vigila Ghostty ni gestiona bloqueos de registros sin procesar.

| Situación | Registros sin procesar |
| --- | --- |
| La sesión se está ejecutando | **Bloqueado** (desde que arranca el shell) |
| El shell sale normalmente | **Desbloqueado** por el shell |
| Se mata el shell / el terminal se cierra sin salida limpia | El bloqueo puede quedar |
| Empieza una sesión nueva | Se limpian los bloqueos de pids muertos; las sesiones vivas conservan el suyo |
| Sesiones antiguas | No bloqueados |
| `./install.sh` de actualización o `--uninstall` | Limpia los bloqueos; usa ventanas nuevas de Ghostty para el nuevo hook |

El bloqueo que deja una sesión muerta lo limpia la siguiente sesión nueva tras
comprobar que el pid ya no es un proceso `script`. Hay una pequeña ventana entre que
`script` abre el registro y que el `.zshrc` del shell pone el flag.

Para acceder antes a un registro activo, ejecuta
`chflags nouappnd ~/ghostty-logs/*.raw.log`. El bloqueo solo protege contra accidentes;
el propietario siempre puede quitarlo. No hay protección contra bucles de lectura; ver
la advertencia de arriba.

### Empezar de nuevo un `.txt`

Borra (`rm`) o mueve (`mv x.txt archivo/`) el `.txt` de una sesión y el demonio
renderiza ese registro sin procesar desde el byte 0 en un `.txt` nuevo: de inmediato
para una sesión activa y en el siguiente escaneo (60 s) para una terminada. Un archivo
movido se deja intacto. Si el demonio se reinicia, las sesiones activas se renderizan de
nuevo desde el byte 0.

Si un editor guarda un `.txt` activo reemplazando el archivo, el archivo nuevo se
considera tuyo y el demonio sigue escribiendo el resto de esa sesión en la copia
antigua, que ya no es visible.

```sh
launchctl print gui/$(id -u)/com.ghostty-session-log.daemon   # estado
launchctl kickstart -k gui/$(id -u)/com.ghostty-session-log.daemon   # reiniciar
```

## Notas

- Los programas de pantalla completa (`vim`, `less`, `top`, …) aparecen en el texto
  como una sola línea de marcador; usa el registro sin procesar para ellos. Si ese
  programa se mata sin restaurar la pantalla, el resto de esa sesión falta en el `.txt`.
- El `.txt` usa el ancho del inicio de la sesión (cambiar el tamaño de la ventana no
  llega al shell dentro de `script`). Las líneas que el terminal partió
  automáticamente se escriben como una sola línea, así que tu editor las ajusta; los
  saltos de línea que imprimió el propio programa se conservan. La salida llega al
  `.txt` unos 0,5 s después de detenerse (las últimas filas se retienen por si el shell
  las redibuja); la línea que sigues escribiendo aparece cuando pulsas Intro.
- Los errores del demonio van a `~/ghostty-logs/daemon.err`.
- No ejecutes `cat` sobre un registro sin procesar en un terminal en uso: reproduce
  las secuencias de escape grabadas (títulos, escrituras al portapapeles) y la salida
  se vuelve a grabar. No hay protección contra bucles; usa el `.txt` para leer un registro.
- Los archivos siguen tu umask predeterminado. Con el `umask 022` habitual en macOS,
  otros usuarios locales pueden leerlos; ejecuta `umask 077` en el shell o
  `chmod 600 ~/ghostty-logs/*` si deben permanecer privados. Los registros nunca se
  borran automáticamente y pueden contener secretos que escribiste.
- Después de cambiar el renderizador, ejecuta `python3 test_ghostty_log.py`.
