import { useSyncExternalStore } from 'react';

/** The page needs a desktop's width: the panel, three cameras and the plots side by side. */
const WIDE = '(min-width: 1024px)';

function subscribe(onChange: () => void) {
  const query = window.matchMedia(WIDE);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

/** Its children on a wide screen; elsewhere a note to open the page on a desktop. The children are not mounted
 * on a narrow one, so a phone never joins the room or dispatches an agent. */
export function DesktopOnly({ children }: { children: React.ReactNode }) {
  const wide = useSyncExternalStore(subscribe, () => window.matchMedia(WIDE).matches);
  if (wide) return children;
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
      <h1 className="text-m font-semibold text-strong">A chronicle of post-training robot-use VLM</h1>
      <p className="text-s text-muted">Open this page on a desktop.</p>
    </div>
  );
}
