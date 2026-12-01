import React from 'react';
import { clsx } from 'clsx';
import { Loader2 } from 'lucide-react';

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'action' | 'danger' | 'outline' | 'ghost';
  size?: 'sm' | 'md' | 'lg';
  loading?: boolean;
  icon?: React.ReactNode;
}

export const Button: React.FC<ButtonProps> = ({
  variant = 'primary',
  size = 'md',
  loading = false,
  icon,
  children,
  className,
  disabled,
  ...props
}) => {
  const baseStyles = 'inline-flex items-center justify-center font-medium transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed disabled:pointer-events-none rounded-md';

  const sizeStyles = {
    sm: 'text-xs px-2.5 py-1.5 gap-1.5',
    md: 'text-sm px-4 py-2 gap-2',
    lg: 'text-base px-5 py-2.5 gap-2.5',
  };

  const variantStyles = {
    primary: 'bg-[var(--brand-purple)] text-white hover:opacity-90 focus:ring-[var(--brand-purple)]',
    action: 'bg-[var(--brand-blue)] text-white hover:opacity-90 focus:ring-[var(--brand-blue)]',
    secondary: 'bg-[var(--muted-fill)] text-[var(--text-primary)] hover:bg-[var(--dr-border)] focus:ring-[var(--dr-ink-2)]',
    danger: 'bg-[var(--depth-0)] text-white hover:opacity-90 focus:ring-[var(--depth-0)]',
    outline: 'border border-[var(--border-line)] bg-transparent text-[var(--text-primary)] hover:bg-[var(--muted-fill)] focus:ring-[var(--brand-purple)]',
    ghost: 'bg-transparent text-[var(--text-secondary)] hover:bg-[var(--muted-fill)] hover:text-[var(--text-primary)] focus:ring-[var(--brand-purple)]',
  };

  return (
    <button
      className={clsx(baseStyles, sizeStyles[size], variantStyles[variant], className)}
      disabled={disabled || loading}
      {...props}
    >
      {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : icon ? <span>{icon}</span> : null}
      {children}
    </button>
  );
};
