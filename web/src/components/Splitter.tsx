import { useRef } from 'react';

/** A drag handle laid over the gap between two panes, so it takes no space: nothing shows until it is hovered or
 * dragged: then a grip and the whole boundary light up. Double-click calls `onReset`, when given.
 * `at` is its position from the parent's left (vertical) or top (horizontal); `onDrag` gets the pointer's
 * position in px from the parent's same edge. */
export function Splitter({
  vertical,
  at,
  onDrag,
  onDone,
  onReset,
}: {
  vertical: boolean;
  at: string;
  onDrag: (px: number, size: number) => void;
  onDone: () => void;
  onReset?: () => void;
}) {
  const dragging = useRef(false);
  return (
    <div
      role="separator"
      aria-orientation={vertical ? 'vertical' : 'horizontal'}
      title={onReset ? 'Drag to resize; double-click to reset' : 'Drag to resize'}
      onPointerDown={(e) => {
        dragging.current = true;
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (!dragging.current) return;
        const box = e.currentTarget.parentElement!.getBoundingClientRect();
        if (vertical) onDrag(e.clientX - box.left, box.width);
        else onDrag(e.clientY - box.top, box.height);
      }}
      onPointerUp={() => {
        dragging.current = false;
        onDone();
      }}
      onDoubleClick={onReset}
      style={vertical ? { left: at } : { top: at }}
      className={`group absolute z-10 flex touch-none select-none items-center justify-center ${
        vertical ? 'inset-y-0 w-3 -translate-x-1/2 cursor-col-resize' : 'inset-x-0 h-3 -translate-y-1/2 cursor-row-resize'
      }`}
    >
      <span className={`absolute bg-transparent transition-colors group-hover:bg-accent/40 group-active:bg-accent/60 ${vertical ? 'inset-y-0 w-px' : 'inset-x-0 h-px'}`} />
      <span className={`relative rounded-sm bg-accent opacity-0 transition-opacity group-hover:opacity-100 group-active:opacity-100 ${vertical ? 'h-10 w-1' : 'h-1 w-10'}`} />
    </div>
  );
}
