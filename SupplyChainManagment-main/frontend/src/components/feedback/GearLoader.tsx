import React from 'react';
import { Card } from '@/components/primitives/Card';

interface GearLoaderProps {
  label?: string;
  size?: 'sm' | 'md' | 'lg';
  compact?: boolean;
  className?: string;
}

const GearSvg: React.FC<{
  fill: string;
  sizeClass: string;
  reverse?: boolean;
  durationSec?: number;
}> = ({ fill, sizeClass, reverse = false, durationSec = 4 }) => (
  <svg
    viewBox="0 0 64 64"
    className={sizeClass}
    style={{
      animation: `spin ${durationSec}s linear infinite ${reverse ? 'reverse' : 'normal'}`,
    }}
    aria-hidden="true"
  >
    <path
      d="M27.6 6h8.8l1.6 6.1a20.6 20.6 0 0 1 5.1 2.1l5.5-3.1 6.2 6.2-3.1 5.5a20.6 20.6 0 0 1 2.1 5.1L60 29.6v8.8l-6.1 1.6a20.6 20.6 0 0 1-2.1 5.1l3.1 5.5-6.2 6.2-5.5-3.1a20.6 20.6 0 0 1-5.1 2.1L36.4 62h-8.8l-1.6-6.1a20.6 20.6 0 0 1-5.1-2.1l-5.5 3.1-6.2-6.2 3.1-5.5a20.6 20.6 0 0 1-2.1-5.1L4 38.4v-8.8l6.1-1.6a20.6 20.6 0 0 1 2.1-5.1l-3.1-5.5 6.2-6.2 5.5 3.1a20.6 20.6 0 0 1 5.1-2.1L27.6 6Z"
      fill={fill}
      stroke="#1e293b"
      strokeWidth="3.2"
      strokeLinejoin="round"
    />
    <circle cx="32" cy="34" r="10.5" fill="#f8fafc" stroke="#1e293b" strokeWidth="3.2" />
  </svg>
);

export const GearLoader: React.FC<GearLoaderProps> = ({
  label = 'Loading data from backend...',
  size = 'md',
  compact = false,
  className = '',
}) => {
  const clusterScale =
    size === 'sm' ? 'scale-75' : size === 'lg' ? 'scale-110' : 'scale-100';

  const content = (
    <div
      role="status"
      aria-live="polite"
      className={`flex flex-col items-center justify-center gap-3 ${
        compact ? 'py-6' : 'py-12'
      } ${className}`}
    >
      <div className={`relative w-24 h-20 flex items-center justify-center ${clusterScale}`}>
        <div className="absolute top-0 left-2">
          <GearSvg fill="#f4cb43" sizeClass="w-11 h-11" durationSec={4.5} />
        </div>
        <div className="absolute top-4 right-1">
          <GearSvg fill="#eb5360" sizeClass="w-10 h-10" reverse durationSec={3.6} />
        </div>
        <div className="absolute bottom-0 left-5">
          <GearSvg fill="#27aae1" sizeClass="w-9 h-9" durationSec={3.2} />
        </div>
      </div>
      {label && (
        <span className="text-xs font-medium text-[var(--text-secondary)]">
          {label}
        </span>
      )}
    </div>
  );

  if (compact) {
    return content;
  }

  return (
    <Card className="flex items-center justify-center">
      {content}
    </Card>
  );
};
