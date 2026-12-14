import React from 'react';
import { AlertTriangle, Lock, LogIn, RefreshCw, SearchX, WifiOff } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import type { ClassifiedApiError } from '@/core/errors/apiErrorClassifier';

interface ApiErrorStateProps {
  error: ClassifiedApiError;
  onRetry?: () => void;
  compact?: boolean;
}

export const ApiErrorState: React.FC<ApiErrorStateProps> = ({ error, onRetry, compact = false }) => {
  const { navigate } = useRouter();

  const icon = (() => {
    switch (error.kind) {
      case 'unauthenticated':
        return <LogIn className="w-6 h-6 text-[var(--brand-purple)]" />;
      case 'forbidden':
        return <Lock className="w-6 h-6 text-[var(--brand-orange)]" />;
      case 'not_found':
        return <SearchX className="w-6 h-6 text-[var(--text-muted)]" />;
      case 'network':
        return <WifiOff className="w-6 h-6 text-[var(--brand-orange)]" />;
      default:
        return <AlertTriangle className="w-6 h-6 text-[var(--brand-orange)]" />;
    }
  })();

  return (
    <Card className={compact ? 'p-4 border-l-4 border-l-[var(--brand-orange)]' : 'p-8 text-center flex flex-col items-center gap-4'}>
      <div className={compact ? 'flex items-start justify-between gap-4' : 'flex flex-col items-center gap-3 max-w-lg'}>
        <div className="flex items-center gap-3">
          {icon}
          <div className={compact ? 'text-left' : 'text-center'}>
            <h3 className="text-sm font-bold text-[var(--text-primary)]">{error.title}</h3>
            <p className="text-xs text-[var(--text-secondary)] mt-1">{error.message}</p>
            <p className="text-[10px] font-mono text-[var(--text-muted)] mt-1">
              {error.code}{error.status > 0 ? ` (HTTP ${error.status})` : ''}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {error.kind === 'unauthenticated' && (
            <Button variant="primary" size="sm" onClick={() => navigate('/login')}>
              Sign In
            </Button>
          )}
          {onRetry && error.kind !== 'forbidden' && error.kind !== 'not_found' && (
            <Button variant="outline" size="sm" icon={<RefreshCw className="w-3.5 h-3.5" />} onClick={onRetry}>
              Retry
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
};
