import React, { useEffect, useRef, useState } from 'react';
import { Calendar, CheckCircle2, FileWarning, MapPin, Package, Truck } from 'lucide-react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { fetchOverviewCounts } from './plantHeadService';

interface ShipmentItem {
  id: string;
  orderId: string;
  route: string;
  carrier: string;
  status: 'Cargo Picked-Up' | 'Delivered' | 'Departed' | 'Booked';
  dateLabel: string;
  p50: string;
  p80: string;
  risk: 'Low' | 'Medium';
}

const SHIPMENTS: ShipmentItem[] = [
  { id: 'SHP-801', orderId: 'SO-2026-0511', route: 'P01 (Chennai) → Sriperumbudur', carrier: 'BlueDart Surface', status: 'Cargo Picked-Up', dateLabel: 'ETD: 19/12/2026', p50: '1 day', p80: '2 days', risk: 'Low' },
  { id: 'SHP-802', orderId: 'SO-2026-0512', route: 'P02 (Noida) → Pune MIDC', carrier: 'TCI Freight', status: 'Departed', dateLabel: 'ETA: 21/12/2026', p50: '1 day', p80: '2 days', risk: 'Medium' },
  { id: 'SHP-803', orderId: 'SO-2026-0509', route: 'P01 (Chennai) → Bengaluru SEZ', carrier: 'DHL Express', status: 'Delivered', dateLabel: 'Delivered: 08/12/2026', p50: '1 day', p80: '1 day', risk: 'Low' },
];

export const PlantHeadLogisticsOverviewView: React.FC = () => {
  const [mapMode, setMapMode] = useState<'Origin' | 'Destination'>('Origin');
  const [selected, setSelected] = useState<ShipmentItem | null>(null);
  const [detailTab, setDetailTab] = useState<'general' | 'flow' | 'map'>('general');
  const [counts, setCounts] = useState<Record<string, number> | null>(null);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    fetchOverviewCounts('logistics')
      .then((res) => setCounts(res.counts))
      .catch(() => {});
  }, []);
  const mapInstanceRef = useRef<L.Map | null>(null);
  const detailMapRef = useRef<HTMLDivElement | null>(null);
  const detailMapInstanceRef = useRef<L.Map | null>(null);

  useEffect(() => {
    if (!selected || detailTab !== 'map' || !detailMapRef.current) return;
    const dmap = L.map(detailMapRef.current).setView([16.5, 77.5], 5);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
    }).addTo(dmap);
    const pts: [number, number][] = [
      [13.0827, 80.2707],
      [15.8281, 78.0373],
      [18.5204, 73.8567],
    ];
    L.polyline(pts, { color: '#2563eb', weight: 3 }).addTo(dmap);
    pts.forEach((p, idx) => L.circleMarker(p, { radius: 6, color: idx === 1 ? '#f59e0b' : '#047857' }).addTo(dmap));
    detailMapInstanceRef.current = dmap;
    return () => {
      detailMapInstanceRef.current?.remove();
      detailMapInstanceRef.current = null;
    };
  }, [selected, detailTab]);

  useEffect(() => {
    if (selected || !mapContainerRef.current) return;
    if (!mapInstanceRef.current) {
      const map = L.map(mapContainerRef.current).setView([20.5937, 78.9629], 4);
      L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; OpenStreetMap contributors',
      }).addTo(map);
      mapInstanceRef.current = map;
    }
    const map = mapInstanceRef.current;
    map.eachLayer((layer) => {
      if (layer instanceof L.Marker) map.removeLayer(layer);
    });
    const hubs =
      mapMode === 'Origin'
        ? [
            { name: 'Chennai Hub (12)', lat: 13.0827, lng: 80.2707, count: '12' },
            { name: 'Noida Hub (15)', lat: 28.5355, lng: 77.391, count: '15' },
          ]
        : [
            { name: 'Pune MIDC (7)', lat: 18.5204, lng: 73.8567, count: '7' },
            { name: 'Bengaluru SEZ (5)', lat: 12.9716, lng: 77.5946, count: '5' },
          ];
    hubs.forEach((h) => {
      const icon = L.divIcon({
        className: '',
        html: `<div style="width:28px;height:28px;border-radius:9999px;background:#047857;color:#fff;font-weight:700;font-size:11px;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,0.3)">${h.count}</div>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
      });
      L.marker([h.lat, h.lng], { icon }).addTo(map).bindPopup(h.name);
    });
    return () => {
      mapInstanceRef.current?.remove();
      mapInstanceRef.current = null;
    };
  }, [mapMode, selected]);

  if (selected) {
    return (
      <div className="space-y-4 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Button size="sm" variant="secondary" onClick={() => setSelected(null)}>
            ← Back to Logistics Overview
          </Button>
          <h1 className="text-xl font-bold text-[var(--text-primary)]">
            {selected.id} ({selected.orderId})
          </h1>
          <Badge variant={selected.status === 'Delivered' ? 'green' : 'blue'}>{selected.status}</Badge>
          {selected.risk !== 'Low' && <Badge variant="orange">Delayed</Badge>}
        </div>

        {/* Top Summary Bar */}
        <Card className="p-4 grid grid-cols-1 md:grid-cols-4 gap-4">
          <div>
            <div className="text-[var(--text-muted)]">Source Location</div>
            <div className="font-semibold text-purple-700">{selected.route.split('→')[0]?.trim()}</div>
            <div className="text-[11px] text-[var(--text-muted)]">Planned Departure: 06:15 AM</div>
          </div>
          <div>
            <div className="text-[var(--text-muted)]">Destination Location</div>
            <div className="font-semibold text-purple-700">{selected.route.split('→')[1]?.trim()}</div>
            <div className="text-[11px] text-[var(--text-muted)]">Planned Arrival: 11:30 PM</div>
          </div>
          <div className="p-2.5 rounded border border-purple-200 bg-purple-50/40 space-y-1">
            <div className="text-[var(--text-muted)]">Next Stop</div>
            <div className="text-sm font-semibold text-blue-600">{selected.route.split('→')[1]?.trim()}</div>
            <div className="text-[11px] text-[var(--text-secondary)]">ETA: {selected.dateLabel}</div>
            <Badge variant="orange">+1h 25m</Badge>
          </div>
          <div className="flex items-center gap-3">
            <svg viewBox="0 0 36 36" className="w-14 h-14 shrink-0">
              <circle cx="18" cy="18" r="14" fill="none" stroke="#1e3a8a" strokeWidth="6" strokeDasharray="55 45" strokeDashoffset="25" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#3b82f6" strokeWidth="6" strokeDasharray="30 70" strokeDashoffset="-30" />
              <circle cx="18" cy="18" r="14" fill="none" stroke="#93c5fd" strokeWidth="6" strokeDasharray="15 85" strokeDashoffset="-60" />
            </svg>
            <div className="text-[11px] space-y-1">
              <div className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 bg-blue-900 rounded-xs" />Planned <strong>4</strong></div>
              <div className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 bg-blue-500 rounded-xs" />Exceptional <strong>1</strong></div>
              <div className="flex items-center gap-1.5"><span className="w-2.5 h-2.5 bg-blue-300 rounded-xs" />Reported On Time <strong>3</strong></div>
            </div>
          </div>
        </Card>

        {/* 3 Tabs */}
        <div className="flex gap-1.5 border-b border-[var(--border-subtle)] pb-2">
          {(
            [
              ['general', 'General Information'],
              ['flow', 'Execution Flow'],
              ['map', 'Map View'],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              onClick={() => setDetailTab(k)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium ${
                detailTab === k ? 'bg-purple-600 text-white' : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {detailTab === 'general' && (
          <Card className="p-5 grid grid-cols-1 md:grid-cols-3 gap-6">
            <div className="space-y-2.5">
              <div><div className="text-[var(--text-muted)]">Carrier:</div><div className="font-medium">{selected.carrier}</div></div>
              <div><div className="text-[var(--text-muted)]">Means of Transport:</div><div className="font-medium">Road Freight</div></div>
              <div><div className="text-[var(--text-muted)]">Shipping Type:</div><div className="font-medium">FTL</div></div>
              <div><div className="text-[var(--text-muted)]">Incoterms:</div><div className="font-medium">DAP</div></div>
              <div><div className="text-[var(--text-muted)]">Dangerous Goods:</div><div className="font-medium">No</div></div>
            </div>
            <div className="space-y-2.5">
              <div><div className="text-[var(--text-muted)]">Number of Unloading Stops:</div><div className="font-medium">1</div></div>
              <div><div className="text-[var(--text-muted)]">Number of Loading Stops:</div><div className="font-medium">1</div></div>
              <div><div className="text-[var(--text-muted)]">Number of Visits:</div><div className="font-medium">3</div></div>
              <div><div className="text-[var(--text-muted)]">Planned Total Distance:</div><div className="font-medium">712 km</div></div>
              <div><div className="text-[var(--text-muted)]">Planned Gross Duration:</div><div className="font-medium">{selected.p50} (P80: {selected.p80})</div></div>
            </div>
            <div className="space-y-2.5">
              <div><div className="text-[var(--text-muted)]">Vehicle:</div><div className="font-medium font-mono">MH-12-AB-1234</div></div>
              <div><div className="text-[var(--text-muted)]">Cargo Weight:</div><div className="font-medium">4,200 KG</div></div>
              <div><div className="text-[var(--text-muted)]">Cargo Volume:</div><div className="font-medium">12.0 MTQ</div></div>
              <div><div className="text-[var(--text-muted)]">Cargo Quantity:</div><div className="font-medium">600 PCS</div></div>
            </div>
          </Card>
        )}

        {detailTab === 'flow' && (
          <Card className="p-4 grid grid-cols-1 md:grid-cols-3 gap-4">
            {[
              { title: 'Loading End (3/4)', loc: selected.route.split('→')[0]?.trim(), status: 'Reported Late', time: '06:15 AM' },
              { title: 'Intermediate Hub (1/2)', loc: 'Regional Checkpoint', status: 'Delay (+1h 25m)', time: '01:10 PM' },
              { title: 'Arrival (0/4)', loc: selected.route.split('→')[1]?.trim(), status: 'Planned', time: '11:30 PM' },
            ].map((s) => (
              <div key={s.title} className="p-3 rounded-lg border border-[var(--border-subtle)] space-y-1">
                <div className="font-semibold text-[var(--text-primary)]">{s.title}</div>
                <div>{s.loc}</div>
                <Badge variant={s.status.includes('Delay') || s.status.includes('Late') ? 'orange' : 'neutral'}>{s.status}</Badge>
                <div className="text-[11px] text-[var(--text-muted)]">Timestamp: {s.time}</div>
              </div>
            ))}
          </Card>
        )}

        {detailTab === 'map' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <Card className="lg:col-span-8 p-3">
              <div ref={detailMapRef} className="h-72 w-full rounded-lg overflow-hidden z-0" />
            </Card>
            <Card className="lg:col-span-4 p-4 space-y-2">
              <div className="font-semibold text-sm text-[var(--text-primary)]">Current Location</div>
              <div><strong>Coordinates:</strong> 15.8281, 78.0373</div>
              <div><strong>Last Updated:</strong> 15 mins ago</div>
              <div><strong>Next Stop:</strong> {selected.route.split('→')[1]?.trim()}</div>
              <div><strong>ETA of Next Stop:</strong> {selected.dateLabel}</div>
            </Card>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2.5">
        <Truck className="w-5 h-5 text-purple-600" />
        <h1 className="text-xl font-bold text-[var(--text-primary)]">Logistics Overview</h1>
        <Badge variant="neutral">Read-Only</Badge>
      </div>

      {counts && (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
          <Card className="p-3"><div className="text-[var(--text-muted)]">Total Shipments</div><div className="text-lg font-bold">{counts.totalShipments ?? 0}</div></Card>
          <Card className="p-3"><div className="text-[var(--text-muted)]">In Transit</div><div className="text-lg font-bold text-blue-600">{counts.inTransit ?? 0}</div></Card>
          <Card className="p-3"><div className="text-[var(--text-muted)]">Delivered</div><div className="text-lg font-bold text-emerald-600">{counts.delivered ?? 0}</div></Card>
          <Card className="p-3"><div className="text-[var(--text-muted)]">Delayed / Risk</div><div className="text-lg font-bold text-amber-600">{counts.delayed ?? 0}</div></Card>
          <Card className="p-3"><div className="text-[var(--text-muted)]">Active Carriers</div><div className="text-lg font-bold">{counts.activeCarriers ?? 0}</div></Card>
        </div>
      )}

      {/* Top Row: In-Transit Shipments Map (8 cols) + Bookmarked Shipments (4 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 text-xs">
        <Card className="lg:col-span-8 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">In-Transit Shipments</h2>
            <div className="flex gap-1">
              {(['Origin', 'Destination'] as const).map((m) => (
                <button
                  key={m}
                  onClick={() => setMapMode(m)}
                  className={`px-2.5 py-1 rounded text-xs font-medium inline-flex items-center gap-1 ${
                    mapMode === m
                      ? 'bg-emerald-700 text-white'
                      : 'border border-[var(--border-subtle)] text-[var(--text-secondary)]'
                  }`}
                >
                  <MapPin className="w-3 h-3" />
                  {m}
                </button>
              ))}
            </div>
          </div>

          <div
            ref={mapContainerRef}
            className="rounded-lg border border-[var(--border-subtle)] overflow-hidden h-64 w-full z-0"
          />
        </Card>

        <Card className="lg:col-span-4 p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Bookmarked Shipments</h2>
            <Badge variant="green">{SHIPMENTS.length}</Badge>
          </div>
          <div className="space-y-2.5">
            {SHIPMENTS.map((s) => (
              <div
                key={s.id}
                onClick={() => setSelected(s)}
                className="p-3 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-surface-hover)] cursor-pointer space-y-1"
              >
                <div className="flex justify-between items-center">
                  <span className="font-mono font-semibold text-[var(--text-primary)]">{s.id}</span>
                  <Badge variant={s.status === 'Delivered' ? 'green' : 'orange'}>{s.status}</Badge>
                </div>
                <div className="text-[var(--text-secondary)]">{s.route}</div>
                <div className="text-[11px] text-[var(--text-muted)]">{s.dateLabel} • {s.carrier}</div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Bottom Row: Exceptions + Arriving Calendar + Status */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
        <Card className="p-4 space-y-2.5">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Exceptions</h2>
          <div className="p-3 rounded-lg border border-[var(--border-subtle)] flex items-center justify-between">
            <span className="inline-flex items-center gap-2"><FileWarning className="w-4 h-4 text-amber-600" />Missing Custom Docs</span>
            <strong className="text-base text-emerald-700">5</strong>
          </div>
          <div className="p-3 rounded-lg border border-[var(--border-subtle)] flex items-center justify-between">
            <span className="inline-flex items-center gap-2"><Calendar className="w-4 h-4 text-amber-600" />ETA / ETD Change</span>
            <strong className="text-base text-emerald-700">16</strong>
          </div>
        </Card>

        <Card className="p-4 space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">Arriving</h2>
            <span className="text-[11px] text-[var(--text-muted)]">December 2026</span>
          </div>
          <div className="grid grid-cols-7 gap-1 text-center text-[11px]">
            {['S', 'M', 'T', 'W', 'T', 'F', 'S'].map((d, i) => (
              <div key={i} className="font-semibold text-[var(--text-muted)] py-0.5">{d}</div>
            ))}
            {Array.from({ length: 21 }, (_, i) => i + 1).map((day) => (
              <div
                key={day}
                className={`py-1 rounded ${
                  day === 15 ? 'bg-emerald-700 text-white font-bold' : day === 19 || day === 21 ? 'bg-emerald-50 text-emerald-900 font-semibold' : 'text-[var(--text-secondary)]'
                }`}
              >
                {day}
              </div>
            ))}
          </div>
        </Card>

        <Card className="p-4 space-y-2">
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">Status</h2>
          {[
            { label: 'Booked', count: 9, icon: Package },
            { label: 'Departed', count: 15, icon: Truck },
            { label: 'Arrived', count: 20, icon: MapPin },
            { label: 'Delivered', count: 50, icon: CheckCircle2 },
          ].map((st) => {
            const Icon = st.icon;
            return (
              <div key={st.label} className="p-2 rounded border border-[var(--border-subtle)] flex items-center justify-between">
                <span className="inline-flex items-center gap-2"><Icon className="w-3.5 h-3.5 text-emerald-700" />{st.label}</span>
                <strong className="text-emerald-700">{st.count}</strong>
              </div>
            );
          })}
        </Card>
      </div>
    </div>
  );
};
