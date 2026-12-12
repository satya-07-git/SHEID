import React, {useEffect, useRef, useState} from 'react';
import {commitLeavingPage, mayLeavePage} from './workspace';

export const PathContext = React.createContext<string>(typeof location !== 'undefined' ? location.pathname : '/');

export function usePath() {
  const [p, set] = useState(location.pathname);
  const current = useRef(location.pathname);
  useEffect(() => {
    const f = () => {
      if (current.current === location.pathname) return;
      if (!mayLeavePage()) {
        history.pushState({}, '', current.current);
        return;
      }
      commitLeavingPage();
      current.current = location.pathname;
      set(location.pathname);
    };
    addEventListener('popstate', f);
    return () => removeEventListener('popstate', f);
  }, []);
  return p;
}

export function go(path: string) {
  if (path === location.pathname) return;
  if (!mayLeavePage()) return;
  commitLeavingPage();
  history.pushState({}, '', path);
  dispatchEvent(new PopStateEvent('popstate'));
  window.scrollTo(0, 0);
}

export function Link({to, children, className = ''}: {to: string; children: React.ReactNode; className?: string}) {
  const currentPath = React.useContext(PathContext);
  const active =
    currentPath === to ||
    (to === '/app/reports' && currentPath.startsWith(to + '/')) ||
    (to === '/app/tasks' && currentPath.startsWith(to + '/')) ||
    (to === '/console/review' && currentPath.startsWith('/console/cases/'));
  return (
    <a
      href={to}
      className={className || undefined}
      aria-current={active ? 'page' : undefined}
      onClick={(e) => {
        if (e.button === 0 && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
          e.preventDefault();
          go(to);
        }
      }}
    >
      {children}
    </a>
  );
}
