import React, { useEffect, useState } from 'react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { DataTable, type Column } from '@/components/data-grid/DataTable';
import { productionApi } from '@/services/api/supplyChainApi';
import { useAuth } from '@/core/auth/AuthContext';
import { classifyApiError, type ClassifiedApiError } from '@/core/errors/apiErrorClassifier';
import { ApiErrorState } from '@/components/feedback/ApiErrorState';
import { Factory, Eye } from 'lucide-react';

interface WorkCenterRow {
  work_center_id: string;
  name: string;
  daily_capacity: string;
  plant_id: string;
}

interface WorkOrderRow {
  pwo_id: string;
  order_id: string;
  bom_id: string;
  target_date: string;
  status: string;
  quantity: string;
  plant_id: string;
}

export const ProductionView: React.FC = () => {
  const { currentPlant } = useAuth();
  const [workCenters, setWorkCenters] = useState<WorkCenterRow[]>([]);
  const [workOrders, setWorkOrders] = useState<WorkOrderRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ClassifiedApiError | null>(null);
  const [reloadSeq, setReloadSeq] = useState(0);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const res = await productionApi.getReadiness(currentPlant);
        if (active) {
          setWorkCenters(res.workCenters || []);
          setWorkOrders(res.workOrders || []);
        }
      } catch (err) {
        if (active) {
          setWorkCenters([]);
          setWorkOrders([]);
          setLoadError(classifyApiError(err, 'Unable to load production readiness.'));
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [currentPlant, reloadSeq]);

  const columns: Column<WorkOrderRow>[] = [
    {
      key: 'pwo_id',
      header: 'Work Order #',
      sortable: true,
      render: (r) => <span className="font-mono font-bold text-[var(--brand-purple)]">{r.pwo_id}</span>,
    },
    {
      key: 'order_id',
      header: 'Sales Order Ref',
      sortable: true,
      render: (r) => <span className="font-mono text-xs">{r.order_id}</span>,
    },
    {
      key: 'bom_id',
      header: 'BOM',
      render: (r) => <Badge variant="blue" size="sm">{r.bom_id}</Badge>,
    },
    {
      key: 'quantity',
      header: 'Planned Qty',
      sortable: true,
      render: (r) => <span className="font-mono font-semibold">{Number(r.quantity).toLocaleString()} PCS</span>,
    },
    {
      key: 'target_date',
      header: 'Target Date',
      sortable: true,
    },
    {
      key: 'status',
      header: 'MES Status',
      render: (r) => (
        <Badge variant={r.status === 'completed' ? 'green' : 'purple'} size="sm" dot>
          {r.status}
        </Badge>
      ),
    },
  ];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Production Planning & Readiness</h1>
          <p className="text-xs text-[var(--text-secondary)] mt-0.5">
            Authoritative MES/ERP manufacturing schedules for Plant {currentPlant}
          </p>
        </div>
        <Badge variant="neutral" dot>
          <Eye className="w-3 h-3" /> Read-Only ERP Integration
        </Badge>
      </div>

      {loadError && <ApiErrorState error={loadError} onRetry={() => setReloadSeq((n) => n + 1)} />}

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {workCenters.map((wc) => (
          <Card key={wc.work_center_id} depth={2} className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between">
              <span className="font-bold text-xs text-[var(--text-primary)]">{wc.name}</span>
              <Factory className="w-4 h-4 text-[var(--brand-purple)]" />
            </div>
            <span className="font-mono text-lg font-bold text-[var(--brand-purple)]">
              {Number(wc.daily_capacity).toLocaleString()} units/day
            </span>
            <span className="text-[11px] text-[var(--text-muted)]">
              {wc.work_center_id} &bull; Plant {wc.plant_id}
            </span>
          </Card>
        ))}
      </div>

      <Card>
        <DataTable
          data={workOrders}
          columns={columns}
          loading={loading}
          pageSize={15}
          keyExtractor={(r) => r.pwo_id}
        />
      </Card>
    </div>
  );
};
