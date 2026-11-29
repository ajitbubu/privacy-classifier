/**
 * Every page's header (web W53): where you are, the title (with an optional state badge), one
 * short line of facts, and the page's main actions on the right. No explanatory sentence under
 * the title (redesign copy rule): a sentence a rule requires sits next to what it qualifies, or
 * goes in `children` here when it qualifies the whole page.
 */
import type { ReactNode } from "react";

export function PageHeader({ crumbs, title, badge, meta, actions, children }: {
  crumbs?: ReactNode;
  title: ReactNode;
  badge?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div className="page-header-text">
        {crumbs}
        <div className="page-title-row">
          <h1 className="page-title">{title}</h1>
          {badge}
        </div>
        {meta && <p className="page-meta">{meta}</p>}
        {children}
      </div>
      {actions}
    </header>
  );
}
