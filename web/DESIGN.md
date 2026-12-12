# The page's design

What the page looks like and the rules it keeps. Read this before changing it.

## Look

The essence of our first page with Rerun's palette and fonts (re_ui's
`color_table.ron` and `dark_theme.ron`): near-black, square corners, 1px
lines, Inter for text, JetBrains Mono for code, labels and numbers. Not
LiveKit's look: no cyan. The tokens are in `src/index.css`:

| | |
| --- | --- |
| surfaces | `app` #000 the page and code, `stage` #0d0d0d panels, tiles and turn boxes, `raised` #171717 the task, `raised2` #212121 buttons |
| lines | `line` #2c2b2b: every border, 1px |
| text | `strong` #fff titles and the task, `fg` #ccc body, `muted` labels, `faint` hints |
| colour | `accent` Rerun's Blue.500 #186add fills the primary action; `accent-fg` #5a81ff is its text on the dark; `ok` green, `bad` red |
| corners | square everywhere: the radius tokens are 0 |
| labels | the `label` utility: 11px mono capitals, spaced 0.14em. Camera and plot names, turn names, status tags, buttons, the state |
| fonts | Inter and JetBrains Mono, bundled (`@fontsource-variable`), not fetched |

## Layout

```
 title (later: navigation)
┌───────────────────────────┐ ┌───────────────────────┐ ┌─────────────┐
│ [ state     ][Reset][Stop]│ │                       │ │ left wrist  │
│                           │ │  top (large)          │ └─────────────┘
│  the turns                │ │                       │ ┌─────────────┐
│                           │ │                       │ │ right wrist │
│                           │ └───────────────────────┘ └─────────────┘
│                           │ ┌───────────────┐ ┌───────────────────────┐
│                           │ │ left arm      │ │ right arm             │
│ [ prompt         ][ Run ] │ │               │ │                       │
└───────────────────────────┘ └───────────────┘ └───────────────────────┘
```

- **Spacing:** one 12px step everywhere: the page's edges, every gap between
  panes, and the panel's padding (`GAP` in `src/layout.ts`). The title is
  indented to line up with the panel's content.
- **Left panel:** bordered. Its top row is a state box with Reset and E-stop
  beside it; the box is the buttons' height and shape and takes the rest of
  the row.
- **Cameras:** one large, the top camera by default; the other two are
  stacked on its right. Click a small one to swap it in; each video keeps its
  element and only moves in the grid. The large one starts whole at the
  feeds' 4:3.
- **Joint plots:** always shown, below the cameras. Each arm's joints over the
  last 10 s, measured solid and commanded dashed.
- **Resizing:** the panel's width and the camera/plot boundary drag. The
  handles show only on hover; double-click the camera one to restore 4:3.
  Both sizes are remembered.
- **Desktop only:** under 1024px the page says to open it on a desktop and
  never joins the room.

## The panel's states

- **State box:** Not ready (dashed ring), Ready (green check), Running (blue
  turning arc), Not connected (red cross; the error on hover).
- **Waiting:** until the robot and the model are both here, the turns' area
  is a panel saying what it waits for ("Joining the room", "Waiting for the
  robot", "Waiting for the model") over a sweeping bar. That isn't repeated in
  the state box.
- **Prompt:** always shown, greyed out until ready. The input and Run are both
  40px tall.

## The turns

- **The task:** a bubble on the right.
- **Each turn:** a `stage` box headed "turn N" (the first is "start", what
  the model starts from). It holds the model's plan as Markdown, then an inset
  card with the code and what came back: the output (red when the cell
  failed), "done", and the frames the model saw (click to enlarge).
- **Status tags:** a turn's header has one only when it stands out: running,
  the error, or done. An ordinary turn has none.
- **Streaming:** replies stream in word by word. The code is hidden from the
  streaming text and appears once, whole, in the card.
- **Working:** while waiting for a reply or a running cell, the word "Working"
  with a light passing over it. It isn't shown while words are arriving.
- **Scrolling:** the turns scroll without a visible bar and follow the newest
  turn until you scroll up.

## Rules

- **No dots:** no status dots, pulsing dots or bullet-like markers. A state
  is coloured text with a line icon.
- **No horizontal rules** between turns: a turn is a box.
- **No visible scroll bars** in the turns.
- **Little text:** say a state once, in one place; no instructions on the
  page. If something needs explaining, it belongs in the README.
- **One height for a row's controls:** every button and input is 40px.
- **Everything is a box:** a group of things sits in its own box with a 1px
  line, not on the bare page. Corners are square.
- **Buttons look like buttons:** they have a fill and a line; the label is
  mono capitals.
- **Not LiveKit's look:** the accent is Rerun's blue, and nothing is cyan.
