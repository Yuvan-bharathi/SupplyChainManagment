import React from 'react';
import { Badge } from '@/components/primitives/Badge';

export type OrderStatusType =
  | 'DRAFT'
  | 'VALIDATING'
  | 'SOURCING'
  | 'COMMITTED'
  | 'IN_PRODUCTION'
  | 'DISPATCHED'
  | 'DELIVERED'
  | 'CANCELLED';

export type GateCheckStatusType = 'PASS' | 'FAIL' | 'PENDING' | 'HOLD';

export type QmsDispositionType = 'PASS' | 'QUARANTINE' | 'FAIL';

export const OrderStatusBadge: React.FC<{ status: OrderStatusType }> = ({ status }) => {
  switch (status) {
    case 'DRAFT':
      return <Badge variant="neutral" dot>{status}</Badge>;
    case 'VALIDATING':
      return <Badge variant="blue" dot>{status}</Badge>;
    case 'SOURCING':
      return <Badge variant="orange" dot>{status}</Badge>;
    case 'COMMITTED':
      return <Badge variant="purple" dot>{status}</Badge>;
    case 'IN_PRODUCTION':
      return <Badge variant="blue" dot>{status}</Badge>;
    case 'DISPATCHED':
      return <Badge variant="purple" dot>{status}</Badge>;
    case 'DELIVERED':
      return <Badge variant="green" dot>{status}</Badge>;
    case 'CANCELLED':
      return <Badge variant="red" dot>{status}</Badge>;
    default:
      return <Badge variant="neutral">{status}</Badge>;
  }
};

export const GateCheckBadge: React.FC<{ status: GateCheckStatusType; label?: string }> = ({
  status,
  label,
}) => {
  const text = label ? `${label}: ${status}` : status;
  switch (status) {
    case 'PASS':
      return <Badge variant="green" dot>{text}</Badge>;
    case 'FAIL':
      return <Badge variant="red" dot>{text}</Badge>;
    case 'HOLD':
      return <Badge variant="orange" dot>{text}</Badge>;
    case 'PENDING':
    default:
      return <Badge variant="blue" dot>{text}</Badge>;
  }
};

export const QmsDispositionBadge: React.FC<{ disposition: QmsDispositionType }> = ({
  disposition,
}) => {
  switch (disposition) {
    case 'PASS':
      return <Badge variant="green" dot>QMS: Pass</Badge>;
    case 'QUARANTINE':
      return <Badge variant="orange" dot>QMS: Quarantine</Badge>;
    case 'FAIL':
      return <Badge variant="red" dot>QMS: Rejected</Badge>;
    default:
      return <Badge variant="neutral">{disposition}</Badge>;
  }
};
