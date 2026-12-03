import React, { useEffect, useState } from 'react';
import * as XLSX from 'xlsx';
import { Button } from '@/components/primitives/Button';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { ordersApi } from '@/services/api/supplyChainApi';
import type { OrderSummaryDto } from '@/services/api/types';
import { useAuth } from '@/core/auth/AuthContext';
import { formatMutationError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { fetchOrdersViewData } from '@/domain/criticalViewActions';
import {
  ArrowLeft,
  ArrowRight,
  ChevronLeft,
  ChevronRight,
  Mail,
  Plus,
  Upload,
  CheckCircle2,
  Download,
} from 'lucide-react';

type ActivePanel = 'orders' | 'email' | 'excel' | 'manual';
type OrderCategoryTab = 'not_confirmed' | 'confirmed';

interface InboundEmailItem {
  messageId: string;
  sender: string;
  subject: string;
  channel: string;
  receivedAt: string;
  workflowId: string;
  customerId?: string;
  customerName?: string;
  productId?: string;
  productName?: string;
  sku?: string;
  quantity?: number;
  requestedDate?: string;
  customerPoNo?: string;
  orderId?: string;
  orderStatus?: string;
  flowStage?: string;
  mailKind?: string;
  preview?: string;
  body?: string;
}

interface CatalogData {
  products: Array<{ productId: string; sku: string; name: string }>;
  customers: Array<{ customerId: string; name: string; email: string; billingAddress: string }>;
  inboundEmails: InboundEmailItem[];
}

interface ExcelRowDraft {
  customerName: string;
  productId: string;
  quantity: number;
  requestedDate: string;
  customerPoNo: string;
  orderType: 'enquiry' | 'confirmed';
  fulfilmentPlan: 'FINISHED_GOODS' | 'PRODUCTION';
  shipTo: string;
}

const NOT_CONFIRMED_STAGES = [
  { id: 'ALL', label: 'All' },
  { id: 'ENQUIRY', label: 'Enquiry' },
  { id: 'QUOTATION_SENT', label: 'Quotation Sent (BOM)' },
  { id: 'PO_ISSUED', label: 'PO Issued' },
];

const CONFIRMED_STAGES = [
  { id: 'ALL', label: 'All' },
  { id: 'IN_WAREHOUSE', label: 'In Warehouse' },
  { id: 'IN_TRANSIT', label: 'In Transit' },
  { id: 'GETTING_RAW_MATERIAL', label: 'Raw Material (Supplier)' },
  { id: 'IN_PRODUCTION', label: 'In Production' },
  { id: 'IN_TRANSPORTATION', label: 'In Transportation' },
  { id: 'DELIVERED_TO_CUSTOMER', label: 'Delivered' },
];

function formatStageLabel(stage?: string): string {
  switch (stage) {
    case 'ENQUIRY':
      return 'Enquiry';
    case 'QUOTATION_SENT':
      return 'Quotation Sent';
    case 'PO_ISSUED':
      return 'PO Issued';
    case 'IN_WAREHOUSE':
      return 'In Warehouse';
    case 'IN_TRANSIT':
      return 'In Transit';
    case 'GETTING_RAW_MATERIAL':
      return 'Raw Material (Supplier)';
    case 'IN_PRODUCTION':
      return 'In Production';
    case 'IN_TRANSPORTATION':
      return 'In Transportation';
    case 'DELIVERED_TO_CUSTOMER':
      return 'Delivered';
    default:
      return stage || '—';
  }
}

function stageBadgeVariant(stage?: string): 'purple' | 'blue' | 'orange' | 'green' | 'neutral' {
  switch (stage) {
    case 'ENQUIRY':
      return 'blue';
    case 'QUOTATION_SENT':
      return 'purple';
    case 'PO_ISSUED':
      return 'orange';
    case 'IN_WAREHOUSE':
      return 'neutral';
    case 'GETTING_RAW_MATERIAL':
      return 'orange';
    case 'IN_PRODUCTION':
      return 'purple';
    case 'IN_TRANSIT':
    case 'IN_TRANSPORTATION':
      return 'blue';
    case 'DELIVERED_TO_CUSTOMER':
      return 'green';
    default:
      return 'neutral';
  }
}

function channelLabel(ch?: string): string {
  if (ch === 'email') return 'Email';
  if (ch === 'excel') return 'Excel';
  return 'Manual';
}

export const OrdersView: React.FC<{ onNavigate: (route: string) => void; initialCreateOpen?: boolean }> = ({
  onNavigate,
  initialCreateOpen = false,
}) => {
  const { currentPlant, currentUser } = useAuth();
  const [orders, setOrders] = useState<OrderSummaryDto[]>([]);
  const [counts, setCounts] = useState<{ notConfirmed: number; confirmed: number }>({
    notConfirmed: 0,
    confirmed: 0,
  });
  const [loading, setLoading] = useState(true);
  const [category, setCategory] = useState<OrderCategoryTab>('not_confirmed');
  const [stageFilter, setStageFilter] = useState<string>('ALL');
  const [planFilter, setPlanFilter] = useState<string>('ALL');
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [totalOrders, setTotalOrders] = useState(0);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyOrderId, setBusyOrderId] = useState<string | null>(null);

  // Active content panel: orders table or inline intake view (email / excel / manual)
  const [activePanel, setActivePanel] = useState<ActivePanel>(
    initialCreateOpen ? 'manual' : 'orders'
  );
  const [catalog, setCatalog] = useState<CatalogData>({
    products: [],
    customers: [],
    inboundEmails: [],
  });

  // Manual Form state
  const [manualCustomerId, setManualCustomerId] = useState('CUS-0001');
  const [manualCustomerName, setManualCustomerName] = useState('');
  const [manualProductId, setManualProductId] = useState('PRD-001');
  const [manualQty, setManualQty] = useState(1000);
  const [manualReqDate, setManualReqDate] = useState('2026-12-28');
  const [manualOrderType, setManualOrderType] = useState<'enquiry' | 'confirmed'>('enquiry');
  const [manualPlan, setManualPlan] = useState<'FINISHED_GOODS' | 'PRODUCTION'>('FINISHED_GOODS');
  const [manualPoNo, setManualPoNo] = useState('');
  const [manualShipTo, setManualShipTo] = useState('');
  const [creating, setCreating] = useState(false);

  // Email Inbox state
  const [selectedEmailId, setSelectedEmailId] = useState<string | null>(null);
  const [mailFilter, setMailFilter] = useState<'ALL' | 'Enquiry' | 'PO Order'>('ALL');
  const [mailSearch, setMailSearch] = useState('');

  // Excel Intake state
  const [excelRows, setExcelRows] = useState<ExcelRowDraft[]>([]);
  const [excelFileName, setExcelFileName] = useState('');

  const loadOrders = async () => {
    setLoading(true);
    const res = await fetchOrdersViewData({
      plantId: currentPlant,
      status: 'ALL',
      category,
      stage: stageFilter,
      plan: category === 'confirmed' ? planFilter : 'ALL',
      page,
      limit: 20,
    });
    setOrders(res.orders);
    if (res.counts) {
      setCounts(res.counts);
    }
    setTotalPages(res.totalPages);
    setTotalOrders(res.totalOrders);
    setLoadError(res.error);
    setLoading(false);
  };

  useEffect(() => {
    setPage(1);
    setStageFilter('ALL');
    if (category === 'not_confirmed') {
      setPlanFilter('ALL');
    }
  }, [currentPlant, category]);

  useEffect(() => {
    setPage(1);
  }, [stageFilter, planFilter]);

  useEffect(() => {
    loadOrders();
  }, [currentPlant, category, stageFilter, planFilter, page]);

  useEffect(() => {
    if (activePanel === 'orders') return;
    ordersApi
      .getCatalog(currentPlant)
      .then((c) => {
        setCatalog(c);
        setSelectedEmailId((prev) =>
          prev && c.inboundEmails.some((m) => m.messageId === prev)
            ? prev
            : (c.inboundEmails[0]?.messageId ?? null)
        );
      })
      .catch(() => {});
  }, [activePanel, currentPlant]);

  const canCreateOrder =
    currentUser.permissions.includes('system.all') ||
    currentUser.permissions.includes('order.create');

  const handleRecordFromEmail = async (
    mail: InboundEmailItem,
    orderType: 'enquiry' | 'confirmed'
  ) => {
    setCreating(true);
    setActionError(null);
    setActionMessage(null);
    try {
      const created = await ordersApi.create({
        intakeChannel: 'email',
        customerId: mail.customerId || 'CUS-0001',
        productId: mail.productId || 'PRD-001',
        quantity: mail.quantity || 1000,
        requestedDate: mail.requestedDate || '2026-12-30',
        orderType,
        customerPoNo: mail.customerPoNo || undefined,
        emailSender: mail.sender,
        emailSubject: mail.subject,
        plantId: currentPlant,
      });
      setActivePanel('orders');
      setActionMessage(`Recorded from mail: ${created.orderNumber}`);
      setCategory(orderType === 'confirmed' ? 'confirmed' : 'not_confirmed');
      await loadOrders();
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to record order from email.'));
    } finally {
      setCreating(false);
    }
  };

  const handleManualSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setActionError(null);
    setActionMessage(null);
    try {
      const created = await ordersApi.create({
        intakeChannel: 'manual',
        customerId: manualCustomerName.trim() ? undefined : manualCustomerId,
        customerName: manualCustomerName.trim() || undefined,
        productId: manualProductId,
        quantity: manualQty,
        requestedDate: manualReqDate,
        orderType: manualOrderType,
        fulfilmentPlan: manualOrderType === 'confirmed' ? manualPlan : undefined,
        customerPoNo: manualPoNo.trim() || undefined,
        shipTo: manualShipTo.trim() || undefined,
        plantId: currentPlant,
      });
      setActivePanel('orders');
      setManualCustomerName('');
      setManualPoNo('');
      setActionMessage(`Recorded ${created.orderNumber}`);
      setCategory(manualOrderType === 'confirmed' ? 'confirmed' : 'not_confirmed');
      await loadOrders();
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to record order.'));
    } finally {
      setCreating(false);
    }
  };

  const handleExcelFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setExcelFileName(file.name);
    const buf = await file.arrayBuffer();
    const wb = XLSX.read(buf, { type: 'array' });
    const firstSheet = wb.SheetNames[0];
    const sheet = wb.Sheets[firstSheet];
    const jsonRows = XLSX.utils.sheet_to_json<Record<string, unknown>>(sheet, { defval: '' });
    const parsed: ExcelRowDraft[] = jsonRows
      .map((r): ExcelRowDraft => {
        const typeRaw = String(r.orderType || r.type || r.status || 'enquiry').toLowerCase();
        const planRaw = String(r.fulfilmentPlan || r.plan || 'FINISHED_GOODS').toUpperCase();
        return {
          customerName: String(r.customerName || r.customer || r.customerId || 'CUS-0001'),
          productId: String(r.productId || r.sku || 'PRD-001'),
          quantity: Number(r.quantity || r.qty || 1000) || 1000,
          requestedDate: String(r.requestedDate || r.date || '2026-12-28'),
          customerPoNo: String(r.customerPoNo || r.poNo || ''),
          orderType: typeRaw.includes('confirm') || typeRaw === 'po' ? 'confirmed' : 'enquiry',
          fulfilmentPlan: planRaw.includes('PROD') ? 'PRODUCTION' : 'FINISHED_GOODS',
          shipTo: String(r.shipTo || ''),
        };
      })
      .filter((r) => r.quantity > 0);
    setExcelRows(parsed);
  };

  const downloadSampleCsv = () => {
    const sample = [
      'customerName,productId,quantity,requestedDate,customerPoNo,orderType,fulfilmentPlan,shipTo',
      'Sagar Mobiles Distribution Pvt Ltd,PRD-001,1500,2026-12-28,,enquiry,PRODUCTION,Chennai',
      'Bharat Digital Traders Pvt Ltd,PRD-002,800,2026-12-22,BDT/PO/2026/881,confirmed,FINISHED_GOODS,Bengaluru',
    ].join('\n');
    const blob = new Blob([sample], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'orders-import-template.csv';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExcelImport = async () => {
    if (excelRows.length === 0) return;
    setCreating(true);
    setActionError(null);
    setActionMessage(null);
    try {
      for (const row of excelRows) {
        await ordersApi.create({
          intakeChannel: 'excel',
          customerName: row.customerName,
          productId: row.productId,
          quantity: row.quantity,
          requestedDate: row.requestedDate,
          customerPoNo: row.customerPoNo || undefined,
          orderType: row.orderType,
          fulfilmentPlan: row.orderType === 'confirmed' ? row.fulfilmentPlan : undefined,
          shipTo: row.shipTo || undefined,
          plantId: currentPlant,
        });
      }
      setActivePanel('orders');
      setActionMessage(`Imported ${excelRows.length} orders from ${excelFileName}`);
      setExcelRows([]);
      setExcelFileName('');
      await loadOrders();
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to import Excel orders.'));
    } finally {
      setCreating(false);
    }
  };

  const handleQuickAdvance = async (
    e: React.MouseEvent,
    row: OrderSummaryDto,
    action: 'SEND_QUOTATION' | 'RECORD_PO' | 'CONFIRM_ORDER'
  ) => {
    e.stopPropagation();
    setBusyOrderId(row.id);
    setActionError(null);
    setActionMessage(null);
    try {
      let poNo = row.customerPoNo;
      if (action === 'RECORD_PO' && (!poNo || poNo.startsWith('ENQ-'))) {
        poNo = `CUST/PO/${row.id.replace('SO-', '')}`;
      }
      await ordersApi.advanceFlow(row.id, {
        action,
        customerPoNo: poNo,
        estimatedCompletionDate: row.estimatedCompletionDate || row.requestedDate,
        quotedCost: row.estimatedCost ?? row.totalAmount,
        fulfilmentPlan: row.fulfilmentPlan || 'FINISHED_GOODS',
      });
      setActionMessage(`${row.orderNumber} updated`);
      await loadOrders();
    } catch (err: unknown) {
      setActionError(formatMutationError(err, 'Unable to update order stage.'));
    } finally {
      setBusyOrderId(null);
    }
  };

  const notConfirmedColumns: Column<OrderSummaryDto>[] = [
    {
      key: 'orderNumber',
      header: 'Order #',
      sortable: true,
      render: (row) => (
        <span className="font-bold text-[var(--brand-purple)] hover:underline flex items-center gap-1">
          {row.orderNumber}
          <ArrowRight className="w-3 h-3" />
        </span>
      ),
    },
    {
      key: 'intakeChannel',
      header: 'Source',
      render: (row) => (
        <Badge variant="neutral" size="sm">
          {channelLabel(row.intakeChannel)}
        </Badge>
      ),
    },
    {
      key: 'customerName',
      header: 'Customer',
      sortable: true,
      render: (row) => (
        <span className="font-medium text-[var(--text-primary)]">{row.customerName}</span>
      ),
    },
    {
      key: 'flowStage',
      header: 'Stage',
      render: (row) => (
        <Badge variant={stageBadgeVariant(row.flowStage)} size="sm" dot>
          {formatStageLabel(row.flowStage)}
        </Badge>
      ),
    },
    {
      key: 'estimatedCompletionDate',
      header: 'Est. Completion',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-secondary)]">
          {row.estimatedCompletionDate || row.requestedDate || '—'}
        </span>
      ),
    },
    {
      key: 'estimatedCost',
      header: 'Cost / Quote',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col font-mono">
          <span className="font-semibold">
            ₹{((row.estimatedCost ?? row.totalAmount) / 100000).toFixed(2)} Lakh
          </span>
          <span className="text-[10px] text-[var(--text-muted)]">{row.totalUnits.toLocaleString()} units</span>
        </div>
      ),
    },
    {
      key: 'actions',
      header: 'Next Step',
      render: (row) => {
        if (!canCreateOrder) return <span className="text-[var(--text-muted)]">—</span>;
        if (row.flowStage === 'ENQUIRY') {
          return (
            <Button
              variant="outline"
              size="sm"
              loading={busyOrderId === row.id}
              onClick={(e) => handleQuickAdvance(e, row, 'SEND_QUOTATION')}
            >
              Send Quotation
            </Button>
          );
        }
        if (row.flowStage === 'QUOTATION_SENT') {
          return (
            <Button
              variant="outline"
              size="sm"
              loading={busyOrderId === row.id}
              onClick={(e) => handleQuickAdvance(e, row, 'RECORD_PO')}
            >
              Record PO
            </Button>
          );
        }
        return (
          <Button
            variant="primary"
            size="sm"
            loading={busyOrderId === row.id}
            onClick={(e) => handleQuickAdvance(e, row, 'CONFIRM_ORDER')}
          >
            Confirm Order
          </Button>
        );
      },
    },
  ];

  const confirmedColumns: Column<OrderSummaryDto>[] = [
    {
      key: 'orderNumber',
      header: 'Order # / PO',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col">
          <span className="font-bold text-[var(--brand-purple)] hover:underline flex items-center gap-1">
            {row.orderNumber}
            <ArrowRight className="w-3 h-3" />
          </span>
          <span className="text-[10px] font-mono text-[var(--text-muted)]">{row.customerPoNo}</span>
        </div>
      ),
    },
    {
      key: 'intakeChannel',
      header: 'Source',
      render: (row) => (
        <Badge variant="neutral" size="sm">
          {channelLabel(row.intakeChannel)}
        </Badge>
      ),
    },
    {
      key: 'customerName',
      header: 'Customer',
      sortable: true,
      render: (row) => (
        <span className="font-medium text-[var(--text-primary)]">{row.customerName}</span>
      ),
    },
    {
      key: 'fulfilmentPlan',
      header: 'Plan',
      render: (row) => (
        <Badge variant={row.fulfilmentPlan === 'FINISHED_GOODS' ? 'blue' : 'purple'} size="sm">
          {row.fulfilmentPlan === 'FINISHED_GOODS' ? 'Finished Goods' : 'After Production'}
        </Badge>
      ),
    },
    {
      key: 'flowStage',
      header: 'Status',
      render: (row) => (
        <Badge variant={stageBadgeVariant(row.flowStage)} size="sm" dot>
          {formatStageLabel(row.flowStage)}
        </Badge>
      ),
    },
    {
      key: 'promisedDate',
      header: 'Delivery Date',
      sortable: true,
      render: (row) => (
        <span className="font-mono text-xs text-[var(--text-primary)]">
          {row.promisedDate || row.requestedDate}
        </span>
      ),
    },
    {
      key: 'totalAmount',
      header: 'Value',
      sortable: true,
      render: (row) => (
        <div className="flex flex-col font-mono">
          <span className="font-semibold">₹{(row.totalAmount / 100000).toFixed(1)} Lakh</span>
          <span className="text-[10px] text-[var(--text-muted)]">{row.totalUnits.toLocaleString()} units</span>
        </div>
      ),
    },
  ];

  const activeStageFilters = category === 'not_confirmed' ? NOT_CONFIRMED_STAGES : CONFIRMED_STAGES;

  return (
    <div className="flex flex-col gap-5">
      {/* Header + 3 Inline Mode Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Orders</h1>
        {canCreateOrder && (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant={activePanel === 'email' ? 'primary' : 'outline'}
              size="sm"
              icon={<Mail className="w-3.5 h-3.5" />}
              onClick={() => setActivePanel((p) => (p === 'email' ? 'orders' : 'email'))}
            >
              From Email
            </Button>
            <Button
              variant={activePanel === 'excel' ? 'primary' : 'outline'}
              size="sm"
              icon={<Upload className="w-3.5 h-3.5" />}
              onClick={() => setActivePanel((p) => (p === 'excel' ? 'orders' : 'excel'))}
            >
              Excel / CSV
            </Button>
            <Button
              variant={activePanel === 'manual' ? 'primary' : 'outline'}
              size="sm"
              icon={<Plus className="w-3.5 h-3.5" />}
              onClick={() => setActivePanel((p) => (p === 'manual' ? 'orders' : 'manual'))}
            >
              Manual Order / Enquiry
            </Button>
          </div>
        )}
      </div>

      {/* Two Primary Order Categories */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-line)]">
        <div className="flex flex-wrap items-center gap-6">
          <button
            type="button"
            onClick={() => {
              setCategory('not_confirmed');
              setActivePanel('orders');
            }}
            className={`pb-2.5 text-xs font-bold border-b-2 transition-colors cursor-pointer ${
              activePanel === 'orders' && category === 'not_confirmed'
                ? 'border-[var(--brand-purple)] text-[var(--brand-purple)]'
                : 'border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            }`}
          >
            Not Confirmed (Enquiries &amp; Quotes) ({counts.notConfirmed})
          </button>
          <button
            type="button"
            onClick={() => {
              setCategory('confirmed');
              setActivePanel('orders');
            }}
            className={`pb-2.5 text-xs font-bold border-b-2 transition-colors cursor-pointer ${
              activePanel === 'orders' && category === 'confirmed'
                ? 'border-[var(--brand-purple)] text-[var(--brand-purple)]'
                : 'border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
            }`}
          >
            Confirmed / Active Orders ({counts.confirmed})
          </button>
        </div>

        {activePanel !== 'orders' && (
          <button
            type="button"
            onClick={() => setActivePanel('orders')}
            className="pb-2.5 text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)] flex items-center gap-1 cursor-pointer"
          >
            <ArrowLeft className="w-3.5 h-3.5" /> Back to Orders List
          </button>
        )}
      </div>

      {actionMessage && (
        <div className="py-2 px-3 bg-emerald-50 border-l-4 border-emerald-600 text-xs text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{actionMessage}</span>
        </div>
      )}

      {actionError && (
        <div className="py-2 px-3 bg-rose-50 border-l-4 border-rose-600 text-xs text-rose-800">
          {actionError}
        </div>
      )}

      {/* Orders List View */}
      {activePanel === 'orders' && (
        <>
          {/* Stage & Plan Filters */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              {activeStageFilters.map((st) => (
                <button
                  type="button"
                  key={st.id}
                  onClick={() => setStageFilter(st.id)}
                  className={`px-3 py-1 rounded-full text-xs font-semibold transition-colors cursor-pointer border ${
                    stageFilter === st.id
                      ? 'bg-[var(--brand-purple)] text-white border-[var(--brand-purple)]'
                      : 'text-[var(--text-secondary)] border-[var(--border-line)] hover:bg-[var(--brand-purple-soft)]'
                  }`}
                >
                  {st.label}
                </button>
              ))}
            </div>

            {category === 'confirmed' && (
              <div className="flex items-center gap-2 text-xs">
                <span className="text-[var(--text-muted)] font-medium">Plan:</span>
                {[
                  { id: 'ALL', label: 'All' },
                  { id: 'FINISHED_GOODS', label: 'Finished Goods' },
                  { id: 'PRODUCTION', label: 'After Production' },
                ].map((p) => (
                  <button
                    type="button"
                    key={p.id}
                    onClick={() => setPlanFilter(p.id)}
                    className={`px-2.5 py-1 rounded text-xs font-semibold cursor-pointer border ${
                      planFilter === p.id
                        ? 'bg-[var(--brand-blue)] text-white border-[var(--brand-blue)]'
                        : 'text-[var(--text-secondary)] border-[var(--border-line)]'
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          {loadError ? (
            <ApiErrorState error={loadError} onRetry={loadOrders} />
          ) : (
            <div className="flex flex-col gap-4">
              <DataTable
                data={orders}
                columns={category === 'not_confirmed' ? notConfirmedColumns : confirmedColumns}
                loading={loading}
                pageSize={20}
                keyExtractor={(item) => item.id}
                onRowClick={(row) => onNavigate(`/app/orders/${row.id}`)}
              />

              {totalPages > 1 && (
                <div className="flex items-center justify-between pt-2 border-t border-[var(--border-line)] text-xs text-[var(--text-secondary)]">
                  <span>
                    Page {page} of {totalPages} ({totalOrders.toLocaleString()} orders)
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={page <= 1}
                      icon={<ChevronLeft className="w-3.5 h-3.5" />}
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                    >
                      Prev
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={page >= totalPages}
                      icon={<ChevronRight className="w-3.5 h-3.5" />}
                      onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* 1. Manual Form (Inline in Page) */}
      {activePanel === 'manual' && (
        <form onSubmit={handleManualSubmit} className="flex flex-col gap-4 max-w-2xl text-xs pt-1">
          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Order Type</span>
              <select
                value={manualOrderType}
                onChange={(e) => setManualOrderType(e.target.value as 'enquiry' | 'confirmed')}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              >
                <option value="enquiry">New Enquiry (Not Confirmed)</option>
                <option value="confirmed">Confirmed Order (PO Received)</option>
              </select>
            </label>

            {manualOrderType === 'confirmed' && (
              <label className="flex flex-col gap-1">
                <span className="font-semibold text-[var(--text-secondary)]">Fulfilment Plan</span>
                <select
                  value={manualPlan}
                  onChange={(e) => setManualPlan(e.target.value as 'FINISHED_GOODS' | 'PRODUCTION')}
                  className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
                >
                  <option value="FINISHED_GOODS">Finished Goods (Warehouse)</option>
                  <option value="PRODUCTION">After Production</option>
                </select>
              </label>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Customer</span>
              <select
                value={manualCustomerId}
                onChange={(e) => setManualCustomerId(e.target.value)}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              >
                {(catalog.customers.length > 0
                  ? catalog.customers
                  : [{ customerId: 'CUS-0001', name: 'Sagar Mobiles Distribution Pvt Ltd' }]
                ).map((c) => (
                  <option key={c.customerId} value={c.customerId}>
                    {c.name} ({c.customerId})
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Or New Customer Name</span>
              <input
                type="text"
                value={manualCustomerName}
                onChange={(e) => setManualCustomerName(e.target.value)}
                placeholder="Optional custom customer name"
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </label>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Product / SKU</span>
              <select
                value={manualProductId}
                onChange={(e) => setManualProductId(e.target.value)}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              >
                {(catalog.products.length > 0
                  ? catalog.products
                  : [{ productId: 'PRD-001', sku: 'OX1-128-MID', name: 'Orion X1 5G 128GB Midnight' }]
                ).map((p) => (
                  <option key={p.productId} value={p.productId}>
                    {p.name} ({p.sku})
                  </option>
                ))}
              </select>
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Quantity</span>
              <input
                type="number"
                min={1}
                required
                value={manualQty}
                onChange={(e) => setManualQty(Number(e.target.value))}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </label>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Requested Date</span>
              <input
                type="date"
                required
                value={manualReqDate}
                onChange={(e) => setManualReqDate(e.target.value)}
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Customer PO #</span>
              <input
                type="text"
                value={manualPoNo}
                onChange={(e) => setManualPoNo(e.target.value)}
                placeholder="Optional for enquiry"
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-semibold text-[var(--text-secondary)]">Ship To</span>
              <input
                type="text"
                value={manualShipTo}
                onChange={(e) => setManualShipTo(e.target.value)}
                placeholder="Delivery city / address"
                className="px-3 py-2 rounded-lg border border-[var(--border-line)] bg-[var(--surface)]"
              />
            </label>
          </div>

          <div className="pt-2 flex justify-end gap-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setActivePanel('orders')}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" size="sm" loading={creating}>
              {manualOrderType === 'confirmed' ? 'Save Confirmed Order' : 'Save Enquiry'}
            </Button>
          </div>
        </form>
      )}

      {/* 2. From Email (Inline Mail Inbox View) */}
      {activePanel === 'email' && (() => {
        const filteredMails = catalog.inboundEmails.filter((m) => {
          if (mailFilter !== 'ALL' && m.mailKind !== mailFilter) return false;
          const q = mailSearch.trim().toLowerCase();
          if (!q) return true;
          return (
            m.sender.toLowerCase().includes(q) ||
            m.subject.toLowerCase().includes(q) ||
            (m.customerName || '').toLowerCase().includes(q) ||
            (m.customerPoNo || '').toLowerCase().includes(q) ||
            (m.sku || '').toLowerCase().includes(q)
          );
        });
        const selectedMail =
          filteredMails.find((m) => m.messageId === selectedEmailId) ||
          filteredMails[0] ||
          null;

        return (
          <div className="flex flex-col gap-3 text-xs">
            {/* Inbox Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                {(['ALL', 'Enquiry', 'PO Order'] as const).map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    onClick={() => setMailFilter(kind)}
                    className={`px-2.5 py-1 rounded text-xs font-semibold cursor-pointer ${
                      mailFilter === kind
                        ? 'bg-[var(--brand-purple)] text-white'
                        : 'text-[var(--text-secondary)] hover:bg-[var(--muted-fill)]'
                    }`}
                  >
                    {kind === 'ALL' ? `Inbox (${catalog.inboundEmails.length})` : kind}
                  </button>
                ))}
              </div>
              <input
                type="text"
                value={mailSearch}
                onChange={(e) => setMailSearch(e.target.value)}
                placeholder="Search mail sender, subject, PO..."
                className="w-64 px-2.5 py-1.5 rounded-lg border border-[var(--border-line)] bg-[var(--surface)] text-xs"
              />
            </div>

            {/* Split Mail Inbox */}
            <div className="grid grid-cols-1 md:grid-cols-12 border border-[var(--border-line)] rounded-lg overflow-hidden h-[520px]">
              {/* Message List */}
              <div className="md:col-span-5 border-b md:border-b-0 md:border-r border-[var(--border-line)] overflow-y-auto divide-y divide-[var(--border-line)]">
                {filteredMails.length === 0 ? (
                  <div className="p-6 text-center text-[var(--text-secondary)]">
                    No emails match your filter.
                  </div>
                ) : (
                  filteredMails.map((m) => {
                    const isSelected = selectedMail?.messageId === m.messageId;
                    return (
                      <button
                        key={m.messageId}
                        type="button"
                        onClick={() => setSelectedEmailId(m.messageId)}
                        className={`w-full text-left px-3 py-2.5 transition-colors cursor-pointer ${
                          isSelected
                            ? 'bg-[var(--brand-purple-soft)]/50 border-l-2 border-l-[var(--brand-purple)]'
                            : 'hover:bg-[var(--muted-fill)]/50'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-[var(--text-primary)] truncate">
                            {m.customerName || m.sender}
                          </span>
                          <span className="text-[10px] text-[var(--text-secondary)] shrink-0">
                            {m.receivedAt.slice(0, 10)}
                          </span>
                        </div>
                        <div className="text-[11px] font-semibold text-[var(--text-primary)] truncate mt-0.5">
                          {m.subject}
                        </div>
                        <div className="flex items-center justify-between gap-2 mt-1">
                          <span className="text-[11px] text-[var(--text-secondary)] truncate">
                            {m.preview || m.sender}
                          </span>
                          <Badge
                            variant={m.mailKind === 'PO Order' ? 'green' : 'orange'}
                            size="sm"
                          >
                            {m.mailKind || 'Enquiry'}
                          </Badge>
                        </div>
                      </button>
                    );
                  })
                )}
              </div>

              {/* Reading Pane */}
              <div className="md:col-span-7 flex flex-col justify-between overflow-y-auto p-5 bg-[var(--surface)]">
                {!selectedMail ? (
                  <div className="m-auto text-[var(--text-secondary)]">
                    Select an email to inspect the received order.
                  </div>
                ) : (
                  <>
                    <div className="flex flex-col gap-4">
                      <div className="pb-3 border-b border-[var(--border-line)]">
                        <div className="flex items-start justify-between gap-2">
                          <h3 className="text-sm font-bold text-[var(--text-primary)]">
                            {selectedMail.subject}
                          </h3>
                          <Badge
                            variant={selectedMail.mailKind === 'PO Order' ? 'green' : 'orange'}
                            size="sm"
                          >
                            {selectedMail.mailKind || 'Enquiry'}
                          </Badge>
                        </div>
                        <div className="text-[11px] text-[var(--text-secondary)] mt-1 flex flex-wrap items-center justify-between gap-2">
                          <span>
                            From: <span className="font-mono text-[var(--text-primary)]">{selectedMail.sender}</span>
                          </span>
                          <span>{selectedMail.receivedAt}</span>
                        </div>
                      </div>

                      <pre className="whitespace-pre-wrap font-sans text-xs text-[var(--text-primary)] leading-relaxed">
                        {selectedMail.body}
                      </pre>

                      {/* Extracted Order Details */}
                      <div className="pt-3 border-t border-[var(--border-line)] grid grid-cols-2 sm:grid-cols-3 gap-3 text-[11px]">
                        <div>
                          <span className="text-[var(--text-secondary)] block">Customer</span>
                          <span className="font-semibold text-[var(--text-primary)]">
                            {selectedMail.customerName || selectedMail.customerId}
                          </span>
                        </div>
                        <div>
                          <span className="text-[var(--text-secondary)] block">Product / SKU</span>
                          <span className="font-semibold text-[var(--text-primary)]">
                            {selectedMail.productName} ({selectedMail.sku})
                          </span>
                        </div>
                        <div>
                          <span className="text-[var(--text-secondary)] block">Quantity</span>
                          <span className="font-mono font-bold text-[var(--text-primary)]">
                            {(selectedMail.quantity || 0).toLocaleString()} units
                          </span>
                        </div>
                        <div>
                          <span className="text-[var(--text-secondary)] block">Requested Date</span>
                          <span className="font-mono font-semibold text-[var(--text-primary)]">
                            {selectedMail.requestedDate || '—'}
                          </span>
                        </div>
                        <div>
                          <span className="text-[var(--text-secondary)] block">Customer PO #</span>
                          <span className="font-mono font-semibold text-[var(--text-primary)]">
                            {selectedMail.customerPoNo || 'Enquiry (No PO)'}
                          </span>
                        </div>
                        <div>
                          <span className="text-[var(--text-secondary)] block">Order Record</span>
                          {selectedMail.orderId ? (
                            <button
                              type="button"
                              onClick={() => onNavigate(`/app/orders/${selectedMail.orderId}`)}
                              className="font-mono font-bold text-[var(--brand-purple)] hover:underline cursor-pointer"
                            >
                              {selectedMail.orderId} ({formatStageLabel(selectedMail.flowStage)})
                            </button>
                          ) : (
                            <span className="text-[var(--text-secondary)]">Not recorded yet</span>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="pt-4 mt-4 border-t border-[var(--border-line)] flex flex-wrap items-center justify-end gap-2">
                      {selectedMail.orderId && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => onNavigate(`/app/orders/${selectedMail.orderId}`)}
                        >
                          Open {selectedMail.orderId}
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        loading={creating}
                        onClick={() => handleRecordFromEmail(selectedMail, 'enquiry')}
                      >
                        Import as Enquiry
                      </Button>
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        loading={creating}
                        onClick={() => handleRecordFromEmail(selectedMail, 'confirmed')}
                      >
                        Confirm as Order
                      </Button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      {/* 3. Excel / CSV Upload (Inline in Page) */}
      {activePanel === 'excel' && (
        <div className="flex flex-col gap-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <input
              type="file"
              accept=".xlsx,.xls,.csv"
              onChange={handleExcelFile}
              className="text-xs file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border file:border-[var(--border-line)] file:bg-[var(--surface)] file:text-xs file:font-semibold"
            />
            <Button
              type="button"
              variant="outline"
              size="sm"
              icon={<Download className="w-3.5 h-3.5" />}
              onClick={downloadSampleCsv}
            >
              Sample CSV
            </Button>
          </div>

          {excelRows.length > 0 && (
            <div className="overflow-x-auto border-y border-[var(--border-line)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-[var(--border-line)] text-[11px] uppercase text-[var(--text-secondary)]">
                    <th className="py-2 pr-3">Customer</th>
                    <th className="py-2 pr-3">Product</th>
                    <th className="py-2 pr-3">Qty</th>
                    <th className="py-2 pr-3">Date</th>
                    <th className="py-2 pr-3">Type</th>
                    <th className="py-2">Plan</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-line)]">
                  {excelRows.map((r, i) => (
                    <tr key={i}>
                      <td className="py-2 pr-3">{r.customerName}</td>
                      <td className="py-2 pr-3 font-mono">{r.productId}</td>
                      <td className="py-2 pr-3 font-mono">{r.quantity}</td>
                      <td className="py-2 pr-3 font-mono">{r.requestedDate}</td>
                      <td className="py-2 pr-3">{r.orderType}</td>
                      <td className="py-2">{r.fulfilmentPlan}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setActivePanel('orders')}>
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={excelRows.length === 0}
              loading={creating}
              onClick={handleExcelImport}
            >
              Import {excelRows.length} Orders
            </Button>
          </div>
        </div>
      )}
    </div>
  );
};
