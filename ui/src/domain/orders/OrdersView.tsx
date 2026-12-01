import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Button } from '@/components/primitives/Button';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { OrderStatusBadge, GateCheckBadge } from '@/components/status/StatusBadge';
import { mockRepository, type OrderRecord } from '@/services/mock/MockRepository';
import { useAuth } from '@/core/auth/AuthContext';
import {
  ShoppingCart,
  CheckCircle2,
  AlertCircle,
  Clock,
  Calendar,
  Layers,
  ArrowRight,
  ShieldCheck,
  FileCheck,
} from 'lucide-react';

export const OrdersView: React.FC<{ onNavigate: (route: string) => void }> = ({ onNavigate }) => {
  const { currentPlant, currentUser } = useAuth();
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [selectedOrder, setSelectedOrder] = useState<OrderRecord | null>(null);
  const [committing, setCommitting] = useState(false);

  useEffect(() => {
    mockRepository.getOrders(currentPlant).then((data) => {
      setOrders(data);
      if (data.length > 0 && !selectedOrder) {
        setSelectedOrder(data[0]);
      }
    });
  }, [currentPlant]);

  const handleApproveCommitment = async () => {
    if (!selectedOrder) return;
    setCommitting(true);
    try {
      await mockRepository.decideApproval(
        'APP-102',
        'APPROVE',
        'Confirmed delivery feasibility against BOM availability and capacity buffer.',
        1
      );
      // Reload order state
      const updated = await mockRepository.getOrderById(selectedOrder.id);
      if (updated) setSelectedOrder(updated);
      const all = await mockRepository.getOrders(currentPlant);
      setOrders(all);
    } finally {
      setCommitting(false);
    }
  };

  const columns: Column<OrderRecord>[] = [
    {
      key: 'orderNumber',
      header: 'Order #',
      sortable: true,
      render: (row) => (
        <span className="font-bold text-[var(--brand-purple)]">{row.orderNumber}</span>
      ),
    },
    {
      key: 'customerName',
      header: 'Customer',
      sortable: true,
    },
    {
      key: 'requestedDate',
      header: 'Requested Date',
      sortable: true,
      render: (row) => (
        <div className="flex items-center gap-1.5 text-xs text-[var(--text-secondary)]">
          <Calendar className="w-3.5 h-3.5 text-[var(--text-muted)]" />
          <span>{row.requestedDate}</span>
        </div>
      ),
    },
    {
      key: 'promisedDate',
      header: 'Promised Date',
      render: (row) =>
        row.promisedDate ? (
          <span className="font-semibold text-emerald-600 flex items-center gap-1">
            <CheckCircle2 className="w-3.5 h-3.5" /> {row.promisedDate}
          </span>
        ) : (
          <span className="text-[var(--text-muted)] italic">Pending Commitment</span>
        ),
    },
    {
      key: 'totalAmount',
      header: 'Total Value',
      sortable: true,
      render: (row) => <span>₹{(row.totalAmount / 100000).toFixed(1)} Lakh</span>,
    },
    {
      key: 'status',
      header: 'Lifecycle Status',
      render: (row) => <OrderStatusBadge status={row.status} />,
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      {/* Title */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Customer Order Management</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Ingestion, parallel gate validation, feasibility analysis and delivery commitment governance
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="primary" size="sm" icon={<ShoppingCart className="w-3.5 h-3.5" />}>
            New Order Intake
          </Button>
        </div>
      </div>

      {/* Orders Table */}
      <Card className="flex flex-col gap-4">
        <DataTable
          data={orders}
          columns={columns}
          keyExtractor={(item) => item.id}
          onRowClick={(row) => setSelectedOrder(row)}
        />
      </Card>

      {/* Selected Order 360 Cockpit */}
      {selectedOrder && (
        <div className="flex flex-col gap-5 pt-2 border-t border-[var(--border-line)]">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <h2 className="text-base font-bold text-[var(--text-primary)]">
                Order Cockpit: {selectedOrder.orderNumber}
              </h2>
              <OrderStatusBadge status={selectedOrder.status} />
              <span className="text-xs text-[var(--text-secondary)] font-medium">
                {selectedOrder.customerName}
              </span>
            </div>
            <span className="text-xs text-[var(--text-muted)] font-mono">
              Version: v{selectedOrder.version}
            </span>
          </div>

          {/* Decoupled Parallel Gates */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Finance Gate Card */}
            <Card
              depth={selectedOrder.financeGate.status === 'PASS' ? 2 : 0}
              className="flex flex-col gap-3"
            >
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
                <div className="flex items-center gap-2">
                  <ShieldCheck className="w-4 h-4 text-[var(--brand-blue)]" />
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Finance Gate (External Boundary)
                  </span>
                </div>
                <GateCheckBadge status={selectedOrder.financeGate.status} />
              </div>

              <p className="text-xs text-[var(--text-secondary)] leading-relaxed">
                {selectedOrder.financeGate.comments}
              </p>

              <div className="grid grid-cols-3 gap-2 pt-1 text-[11px] text-[var(--text-muted)]">
                <div>Credit: {selectedOrder.financeGate.creditLimitChecked ? '✓ Checked' : '✗ Hold'}</div>
                <div>Overdue: {selectedOrder.financeGate.overdueInvoicesChecked ? '✓ Zero' : '✗ Unpaid'}</div>
                <div>Margin: {selectedOrder.financeGate.minMarginChecked ? '✓ Valid' : '✗ Below'}</div>
              </div>
            </Card>

            {/* Inventory & Material Feasibility Gate Card */}
            <Card
              depth={selectedOrder.inventoryGate.hasShortage ? 3 : 2}
              className="flex flex-col gap-3"
            >
              <div className="flex items-center justify-between border-b border-[var(--border-line)] pb-2.5">
                <div className="flex items-center gap-2">
                  <Layers className="w-4 h-4 text-[var(--brand-orange)]" />
                  <span className="font-bold text-xs text-[var(--text-primary)]">
                    Inventory Gate (Decision 11 BOM Availability)
                  </span>
                </div>
                <GateCheckBadge status={selectedOrder.inventoryGate.status} />
              </div>

              {selectedOrder.inventoryGate.hasShortage ? (
                <div className="flex flex-col gap-2">
                  <p className="text-xs text-amber-700 dark:text-amber-300">
                    BOM explosion detected <strong>{selectedOrder.inventoryGate.shortageItemsCount} component shortages</strong>. Sourcing initiated with RFQ Agent (`AGT-11`).
                  </p>
                  <button
                    onClick={() => onNavigate('/app/procurement')}
                    className="text-xs text-[var(--brand-purple)] font-semibold underline hover:opacity-80 flex items-center gap-1 w-fit"
                  >
                    View RFQ & Sourcing Quotes <ArrowRight className="w-3 h-3" />
                  </button>
                </div>
              ) : (
                <p className="text-xs text-emerald-700 dark:text-emerald-300">
                  All Bill of Materials components are physically available or confirmed on-hand.
                </p>
              )}

              <div className="text-[11px] text-[var(--text-muted)]">
                BOM Status: {selectedOrder.inventoryGate.bomExplosionComplete ? 'Exploded & Verified' : 'In Progress'}
              </div>
            </Card>
          </div>

          {/* Delivery Feasibility Assessment Card */}
          <Card className="flex flex-col gap-3 bg-[var(--kg-bg-2)]">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Clock className="w-4 h-4 text-[var(--brand-purple)]" />
                <span className="font-bold text-xs text-[var(--text-primary)]">
                  Delivery Feasibility Assessment & Commitment Gate
                </span>
              </div>
              <span className="text-[11px] text-[var(--text-muted)]">
                Production Planning Integration: Read-Only
              </span>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
              <div className="p-3 bg-[var(--surface)] rounded-lg border border-[var(--border-line)]">
                <span className="text-[var(--text-muted)] block text-[11px]">Customer Requested Date</span>
                <span className="font-bold text-sm text-[var(--text-primary)]">
                  {selectedOrder.requestedDate}
                </span>
              </div>

              <div className="p-3 bg-[var(--surface)] rounded-lg border border-[var(--border-line)]">
                <span className="text-[var(--text-muted)] block text-[11px]">Calculated Promise Date</span>
                <span className="font-bold text-sm text-[var(--brand-purple)]">
                  {selectedOrder.feasibility.suggestedPromiseDate}
                </span>
                <span className="text-[10px] text-[var(--text-muted)] block mt-0.5">
                  Earliest build slot: {selectedOrder.feasibility.earliestAssemblyDate}
                </span>
              </div>

              <div className="p-3 bg-[var(--surface)] rounded-lg border border-[var(--border-line)] flex items-center justify-between">
                <div>
                  <span className="text-[var(--text-muted)] block text-[11px]">Commitment Status</span>
                  <span className="font-bold text-xs">
                    {selectedOrder.promisedDate ? 'COMMITTED' : 'Awaiting Approval'}
                  </span>
                </div>
                {!selectedOrder.promisedDate && (
                  <Button
                    variant="primary"
                    size="sm"
                    loading={committing}
                    icon={<FileCheck className="w-3.5 h-3.5" />}
                    onClick={handleApproveCommitment}
                    disabled={currentUser.role !== 'Order Commitment Approver' && currentUser.role !== 'Supply Chain Manager' && currentUser.role !== 'Platform Administrator'}
                  >
                    Commit Promise
                  </Button>
                )}
              </div>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
};
