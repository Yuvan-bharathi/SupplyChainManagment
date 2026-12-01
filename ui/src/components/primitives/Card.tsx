import React from 'react';
import { clsx } from 'clsx';

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  glass?: boolean;
  depth?: 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7;
}

export const Card: React.FC<CardProps> = ({
  glass = false,
  depth,
  className,
  children,
  ...props
}) => {
  return (
    <div
      className={clsx(
        'rounded-xl border border-[var(--border-line)] p-5 transition-shadow',
        glass ? 'bg-[var(--node-glass)] backdrop-blur-md' : 'bg-[var(--surface)]',
        'shadow-sm hover:shadow',
        depth !== undefined && `border-l-4 border-l-[var(--depth-${depth})]`,
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
};
