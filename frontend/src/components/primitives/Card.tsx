import React from 'react';
import { clsx } from 'clsx';

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  glass?: boolean;
  depth?: 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7;
}

export const Card: React.FC<CardProps> = ({
  glass: _glass = false,
  depth: _depth,
  className,
  children,
  ...props
}) => {
  return (
    <div
      className={clsx(
        'py-1',
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
};
