import { useRef } from 'react';

/** A drag handle laid over the boundary between two panes, so it takes no space.
 * `at` is its position in px from the parent's left (vertical) or top (horizontal);
 * `onDrag` gets the pointer's position in px from the parent's same edge. */
export function Splitter({
  vertical,
  at,
  onDrag,
  onDone,
}: {
  vertical: boolean;
  at: string;
  onDrag: (px: number, size: number) => void;
  onDone: () => void;
}) {
  const dragging = useRef(false);
  return (
    <div
      role="separator"
      aria-orientation={vertical ? 'vertical' : 'horizontal'}
      title="Drag to resize"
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
      style={vertical ? { left: at } : { top: at }}
      className={`group absolute z-10 flex items-center justify-center ${
        vertical ? 'inset-y-0 w-2 -translate-x-1/2 cursor-col-resize' : 'inset-x-0 h-2 -translate-y-1/2 cursor-row-resize'
      }`}
    >
      <span
        className={`bg-transparent transition-colors group-hover:bg-accent1 group-active:bg-accent1 ${
          vertical ? 'h-full w-px' : 'h-px w-full'
        }`}
      />
    </div>
  );
}
