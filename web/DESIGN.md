# The page's design

What the page looks like and the rules it keeps. Read this before changing it.

## Look

The essence of our first page with Rerun's palette and fonts (re_ui's
`color_table.ron` and `dark_theme.ron`): near-black, square corners, 1px
lines, Inter for text, JetBrains Mono for code, labels and numbers. Not
LiveKit's look: no cyan. The tokens are in `src/index.css`:

| | |
| --- | --- |
| surfaces | `app` #000 the page and code, `stage` #0d0d0d panels, tiles and the state box, `raised` #171717 the task, `raised2` #212121 buttons |
| lines | `line` #1c1c1c: every border, 1px, barely there; the plot grid fainter still |
| text | `strong` #fff titles and the task, `fg` #ccc body, `muted` labels, `faint` hints |
| colour | `accent` Rerun's Blue.500 #186add fills the primary action; `accent-fg` #5a81ff is its text on the dark; `ok` green, `bad` red |
| corners | square everywhere: the radius tokens are 0 |
| labels | the `label` utility: 11px mono capitals, spaced 0.14em. Camera and plot names, turn names, status tags, buttons, the state |
| fonts | Inter and JetBrains Mono, bundled (`@fontsource-variable`), not fetched |

## Layout

```
 [≡]  title (the menu button is planned; see below)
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

- **State box:** the one place a state is said. "Joining the room",
  "Waiting for the robot", "Waiting for the model" and "Running" have a
  turning arc; "Ready" a green check; "Not connected" a red cross, with the
  error on hover. The turns' area stays empty until there are turns.
- **Prompt:** always shown, greyed out until ready. The input and Run are both
  40px tall.

## The turns

- **The task:** a bubble on the right.
- **Each turn:** not boxed; turns are set apart by space. A label "turn N"
  (the first is "start", what the model starts from), then the model's plan as
  Markdown, then a card with the code and what came back: the output (red when
  the cell failed), "done", and the frames the model saw (click to enlarge).
- **Status tags:** right after the turn's label, only when it stands out:
  running, the error, or done. An ordinary turn has none.
- **Streaming:** replies stream in word by word. The code is hidden from the
  streaming text and appears once, whole, in the card.
- **Working:** while waiting for a reply or a running cell, the word "Working"
  with a light passing over it. It isn't shown while words are arriving.
- **Scrolling:** the turns scroll without a visible bar and follow the newest
  turn until you scroll up.

## The header and its menu (planned)

```
 [≡]  A chronicle of post-training robot-use VLM
┌─────────────┐
│ LIVE        │  the drawer, over the page
│ CHRONICLE   │
│   post one  │
│   post two  │
│ EPISODES    │
│ ABOUT       │
└─────────────┘
```

- **Header:** 56px tall, on the page's black, no line under it. From the
  left: the menu button, then the title. The menu button's left edge lines up
  with the panel's content (where the title is now), and the title follows
  one 12px step after it. Anything added on the right later (a link, a
  version) is a `label` in `muted`.
- **Menu button:** a 40px square, like the other buttons (`raised2` fill,
  1px line). It shows a line icon of three 16px strokes, 1.5px wide, in
  `currentColor`, and a cross while the menu is open.
- **Drawer:** slides in from the left under the header, the full height
  below it, 320px wide. It has a `stage` fill and a 1px line on its right;
  the page behind is dimmed to `black/60`. Esc, a click outside, the button
  again, or following a link closes it. Focus stays inside it while it's open.
- **Items:** 40px rows, Inter `text-s` in `fg`, with a `raised` fill on hover.
  Groups are headed by a `label` in `faint`; a group's items are indented one
  step. The current page is in `accent-fg`, with a 2px `accent` bar at the
  row's left edge. No icons beside items and no dots.
- **One shell:** every page shares the header and the menu; only what's
  under the header changes. The robot page keeps its layout; the others
  follow the guides below.

## Other pages: guides

For pages to come (a blog, a chronicle of the work, lists of episodes or
evals). They take the same tokens and rules as the robot page; anything
new gets a token in `src/index.css` and a line here.

- **Reading width:** prose sits in a column at most 720px wide, centred
  under the header with the page's 12px edges. Figures, videos and wide
  tables may break out to 960px.
- **Post title:** 28px Inter, semibold, `strong` (a new `--text-xl` token
  when the first post is built). Under it, the meta line is one `label` in
  `faint`: date · author · tags.
- **Body:** Inter `text-m` (15px), line height 1.7, in `fg`, with 16px
  between paragraphs. `##` is 18px semibold `strong`, 40px above and 12px
  below; `###` is 15px semibold. No more levels than that.
- **Links:** `accent-fg`, underlined on hover only. One colour for visited
  and unvisited links.
- **Code:** blocks are the turns' code card: `app` fill, 1px line,
  JetBrains Mono 12px, the same highlighting. Inline code is a `raised2`
  chip.
- **Figures and video:** in a 1px-line frame with square corners, at their
  own aspect (video at 16:9). Captions go below, Inter 13px in `muted`; a
  figure's number, if any, is a `label`. Videos use the browser's controls
  and don't autoplay with sound.
- **Charts:** drawn like the joint plots: a `stage` tile, a grid fainter
  than the lines, axis numbers in JetBrains Mono 11px `faint`, series in the
  plot palette (`COLORS` in `Viewer.tsx`). The legend is each series' name
  in its own colour, with no swatches or dots.
- **Tables:** a header row of `label`s in `muted`, and rows split by 1px
  `line` rules (the one place rules go between items). Numbers are in mono,
  right-aligned, `tabular-nums`.
- **Notes and results:** a box with a `stage` fill and a 1px line, headed by
  a `label` (NOTE, RESULT). Colour only when it means something: `bad` for a
  failure, `ok` for a pass.
- **Quotes:** indented one step, with a 2px `line` bar on the left, in
  `muted`.
- **Lists in prose** keep a small marker in `faint`: the one marker the "no
  dots" rule allows, since it's punctuation, not a status.
- **Lists of posts or episodes:** rows, not cards, set apart by space. A
  date `label` in `faint` on the left, then the title in Inter `text-m`
  `strong`, and one line of summary in `muted` under it; a `raised` fill
  on hover.
- **Galleries** (episodes, eval runs): tiles like the camera tiles, with the
  name as a `label` chip in the bottom-left corner.
- **Tags:** `label`s on a `raised2` fill, like the turns' status tags.
- **Loading and empty:** say it once, where the thing will appear: a turning
  arc and a `label`, or the shimmer for text on its way. Leave empty space
  empty; don't fill it with instructions.
- **Forms:** inputs are 40px, with a `stage` fill, a 1px line, and an
  `accent` border on focus. Buttons are as above; the primary one is the
  `accent` fill.
- **Small screens:** the robot page is desktop only. Whether reading pages
  (posts) should work on a phone is still open; decide it when the first
  one is built.

## Trying it

`?demo` (e.g. http://localhost:5173/?demo) shows the page with a made-up
episode and no room: every kind of turn, a notice, frames, camera pictures
and moving joint plots. `?demo=ready` shows it idle. The data is in
`src/demo.ts`.

## Rules

- **No dots:** no status dots, pulsing dots, swatches or bullet-like
  markers. A state is coloured text with a line icon. The faint markers of
  lists in prose are the one exception.
- **No horizontal rules or boxes** between turns: space sets them apart.
- **No visible scroll bars** in the turns.
- **Little text:** say a state once, in one place; no instructions on the
  page. If something needs explaining, it belongs in the README.
- **One height for a row's controls:** every button and input is 40px.
- **Boxes for the page's parts:** the panel, the tiles, the state box, the
  code cards each have a 1px line, barely there. Corners are square.
- **Buttons look like buttons:** they have a fill and a line; the label is
  mono capitals.
- **Not LiveKit's look:** the accent is Rerun's blue, and nothing is cyan.
