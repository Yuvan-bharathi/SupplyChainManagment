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
    purple: 'bg-[var(--brand-purple-soft)] text-[var(--brand-purple)] border border-[var(--brand-purple)]/25',
    blue: 'bg-[var(--brand-blue-soft)] text-[#2563eb] border border-[var(--brand-blue)]/25',
    orange: 'bg-[var(--brand-peach-soft)] text-[#c2410c] border border-[var(--brand-orange)]/30',
    green: 'bg-emerald-50 text-emerald-800 border border-emerald-200',
    red: 'bg-rose-50 text-rose-800 border border-rose-200',
    gray: 'bg-[var(--muted-fill)] text-[var(--text-secondary)] border border-[var(--border-line)]',
    neutral: 'bg-[var(--kg-bg-2)] text-[var(--text-secondary)] border border-[var(--border-line)]',
  };

  const dotColors = {
    purple: 'bg-[var(--brand-purple)]',
    blue: 'bg-[var(--brand-blue)]',
    orange: 'bg-[var(--brand-orange)]',
    green: 'bg-emerald-600',
    red: 'bg-rose-600',
    gray: 'bg-slate-400',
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
