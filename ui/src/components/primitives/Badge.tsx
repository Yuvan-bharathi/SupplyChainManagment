import React from 'react';
import { clsx } from 'clsx';

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: 'purple' | 'blue' | 'orange' | 'green' | 'red' | 'gray' | 'neutral';
  size?: 'sm' | 'md';
  dot?: boolean;
}

export const Badge: React.FC<BadgeProps> = ({
  variant = 'neutral',
  size = 'md',
  dot = false,
  className,
  children,
  ...props
}) => {
  const sizeStyles = {
    sm: 'text-[11px] px-2 py-0.5 font-medium',
    md: 'text-xs px-2.5 py-1 font-semibold',
  };

  const variantStyles = {
    purple: 'bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] border border-[var(--brand-purple)]/20',
    blue: 'bg-[var(--brand-blue-soft)] text-[var(--brand-blue)] border border-[var(--brand-blue)]/20',
    orange: 'bg-[var(--brand-peach-soft)] text-[var(--brand-orange)] border border-[var(--brand-orange)]/20',
    green: 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300 border border-emerald-500/20',
    red: 'bg-rose-50 text-rose-700 dark:bg-rose-950/40 dark:text-rose-300 border border-rose-500/20',
    gray: 'bg-[var(--muted-fill)] text-[var(--muted-ink)] border border-[var(--border-line)]',
    neutral: 'bg-[var(--dr-card)] text-[var(--text-secondary)] border border-[var(--border-line)]',
  };

  const dotColors = {
    purple: 'bg-[var(--brand-purple)]',
    blue: 'bg-[var(--brand-blue)]',
    orange: 'bg-[var(--brand-orange)]',
    green: 'bg-emerald-500',
    red: 'bg-rose-500',
    gray: 'bg-gray-400',
    neutral: 'bg-slate-400',
  };

  return (
    <span
      className={clsx(
        'inline-flex items-center gap-1.5 rounded-full uppercase tracking-wider',
        sizeStyles[size],
        variantStyles[variant],
        className
      )}
      {...props}
    >
      {dot && <span className={clsx('w-1.5 h-1.5 rounded-full', dotColors[variant])} />}
      {children}
    </span>
  );
};
