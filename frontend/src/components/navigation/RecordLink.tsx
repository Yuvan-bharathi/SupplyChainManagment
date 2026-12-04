import React from 'react';
import { useRouter } from '@/core/router/RouterContext';

/** A record id that opens its detail page. */
export const RecordLink: React.FC<{ to: string; id: string | null | undefined; className?: string }> = ({
  to,
  id,
  className = '',
}) => {
  const { navigate } = useRouter();
  if (!id) return <span>—</span>;
  return (
    <button
      type="button"
      className={`font-mono font-semibold text-[var(--brand-purple)] hover:underline cursor-pointer text-left ${className}`}
      onClick={(e) => {
        e.stopPropagation();
        navigate(`${to}/${encodeURIComponent(id)}`);
      }}
    >
      {id}
    </button>
  );
};
