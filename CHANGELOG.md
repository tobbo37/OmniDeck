# Cambios

Todas las versiones de OmniDeck, de la más nueva a la más vieja. Cada versión publicada en
[Releases](https://github.com/tobbo37/OmniDeck/releases) trae su `OmniDeck.zip`.

## [1.5.2] - 2026-12-27

### Corregido
- Al iniciar Windows ya no queda abierta una ventana de PowerShell en blanco. La tarea de inicio ahora arranca todo
  por `bandeja.vbs`, sin ninguna consola, y el servidor se inicia sin ventana. En instalaciones existentes se corrige
  sola, o al volver a ejecutar `instalar.bat`.

### Agregado
- `CHANGELOG.md`: las notas de cada Release se arman desde acá.

## [1.5.1]

### Cambiado
- La burbuja de perfiles del celular se puede arrastrar con el dedo: se adhiere al borde más cercano, justo donde la
  sueltes, y recuerda su posición. El abanico se abre siempre hacia donde hay lugar.
- Editor: se quitaron los botones "Carpeta" y "Agregar" del encabezado (se agrega con el "+" de la grilla) y las opciones
  "Abrir Spotify + Mixer" y "Abrir el Mixer" del menú de acciones. Los botones que ya las usaban siguen funcionando.

## [1.5.0]

### Agregado
- Perfiles con ícono propio y selector en forma de burbuja con abanico de círculos.
- Íconos del propio deck (micrófono silenciado, auriculares silenciados, Mixer, etc.) para botones y perfiles.
- `/api/mixer_debug` (solo desde la PC): muestra de dónde sale el nombre y el ícono de cada programa del Mixer.

### Cambiado
- El Mixer toma primero el nombre y el ícono que el programa declara en su sesión de audio (lo mismo que muestra el
  Mezclador de volumen de Windows).
- Los atajos de teclado no distinguen mayúsculas (`Alt`, `alt`, `ALT + TAB`) y entienden nombres en español. Si un botón
  falla, el celular muestra un aviso con el motivo.
- El botón para subir íconos dice "Agregar imagen o GIF…".

### Corregido
- Editor: al activar "El ícono ocupa todo el botón" (o cualquier interruptor lejos del tope) toda la ventana se desplazaba.

## [1.4.0]

### Agregado
- Perfiles y carpetas de botones.
- Aspecto de cada botón: ícono a pantalla completa y texto configurable (posición, tamaño, color, tipografía).
- Íconos GIF animados y subcarpetas de íconos.
- Atajos de teclado en modo "apretar y soltar", "mantener" o "alternar".
- Integración con OBS Studio (escenas, grabar, transmitir, silenciar fuentes, repetición) sin plugins.
- Dirección para el celular bien visible, con código QR: en el editor, el instalador y el menú de la bandeja.
- `desinstalar.bat`.

## [1.3.0]

### Cambiado
- El proyecto pasa a llamarse **OmniDeck** (antes StreamDeck).
- Aviso de versión nueva desde la bandeja y actualización con un clic.
- Un solo acceso directo (`abrir.bat` / escritorio) que arranca el servidor y la bandeja en segundo plano.
- Mixer: nombre e ícono reales de cada programa (por ejemplo "Minecraft" en vez de "javaw").
