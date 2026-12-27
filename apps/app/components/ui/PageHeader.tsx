/**
 * Page Header Component
 * Title, one line about the page, and its actions. The layout shows where the page is.
 */

import { ReactNode } from "react";

interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

export function PageHeader({
  title,
  description,
  actions,
  className = "",
}: PageHeaderProps) {
  return (
    <div className={`mb-4 ${className}`}>
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <div className="flex-1 min-w-0">
          <h1 className="text-[26px] font-medium leading-8 tracking-[-0.02em] text-foreground">
            {title}
          </h1>
          {description && (
            <p className="mt-1 max-w-3xl text-[13px] text-muted-foreground">
              {description}
            </p>
          )}
        </div>

        {/* Actions */}
        {actions && (
          <div className="flex items-center gap-3">
            {actions}
          </div>
        )}
      </div>
    </div>
  );
}
