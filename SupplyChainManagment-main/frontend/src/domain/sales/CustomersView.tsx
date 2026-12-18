import React, { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Building2, Edit3, Mail, MapPin, PackageCheck, Phone, Plus, Search, Trash2 } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { apiClient } from '@/services/api/client';
import { INITIAL_CUSTOMERS, INITIAL_ORDERS, type SalesCustomer } from './salesService';

type CustomerType = 'OEM' | 'Distributor' | 'Dealer';

interface ExtendedCustomer extends SalesCustomer {
  customerType: CustomerType;
  contacts: { name: string; email: string; phone: string; department: string; primary: boolean }[];
  addresses: { address: string; city: string; state: string; pin: string; preferred: boolean }[];
  creditLimit: string;
  currency: string;
  taxInfo: string;
}

const SEED_CUSTOMERS: ExtendedCustomer[] = INITIAL_CUSTOMERS.map((c, idx) => ({
  ...c,
  customerType: idx === 0 ? 'OEM' : idx === 1 ? 'Distributor' : 'Dealer',
  contacts: [
    { name: c.contactPerson, email: c.email, phone: c.phone, department: 'Procurement', primary: true },
  ],
  addresses: [
    {
      address: c.shipToAddresses[0] ?? 'Registered Plant',
      city: c.deliveryLocation.split(',')[0]?.trim() ?? 'Chennai',
      state: c.deliveryLocation.split(',')[1]?.trim() ?? 'TN',
      pin: idx === 0 ? '602105' : idx === 1 ? '410501' : '562110',
      preferred: true,
    },
  ],
  creditLimit: idx === 0 ? '₹2.5 Cr' : idx === 1 ? '₹1.2 Cr' : '₹3.0 Cr',
  currency: 'INR',
  taxInfo: `GSTIN ${c.gstin} • Regular`,
}));

function getShortOrderStatus(rawStatus: string): { label: string; variant: 'green' | 'blue' | 'orange' | 'red' | 'neutral' } {
  const s = (rawStatus || '').toUpperCase();
  if (s === 'CONFIRMED') return { label: 'Confirmed', variant: 'green' };
  if (s === 'ON_HOLD' || s === 'REJECTED' || s === 'VALIDATION_HOLD') return { label: 'On Hold', variant: 'red' };
  if (s === 'APPROVAL_PENDING') return { label: 'Plant Head Review', variant: 'orange' };
  if (s === 'DEPT_APPROVAL_PENDING') return { label: 'Dept Approval', variant: 'orange' };
  if (s === 'FEASIBILITY_PENDING') return { label: 'Feasibility', variant: 'blue' };
  if (s === 'PENDING_VALIDATION') return { label: 'Validation', variant: 'blue' };
  return { label: rawStatus || 'Pending', variant: 'neutral' };
}

export const CustomersView: React.FC = () => {
  const { navigate } = useRouter();
  const [customers, setCustomers] = useState<ExtendedCustomer[]>(SEED_CUSTOMERS);
  const [orders, setOrders] = useState<Array<{
    id: string;
    salesOrderNumber?: string | null;
    poNumber: string;
    customerId: string;
    customerName: string;
    material: string;
    quantity: number;
    uom: string;
    requestedDate: string;
    promisedDate: string;
    plant: string;
    status: string;
  }>>(
    INITIAL_ORDERS.map((o) => ({
      id: o.id,
      salesOrderNumber: o.id,
      poNumber: o.poNumber,
      customerId: o.customerId,
      customerName: o.customerName,
      material: o.material,
      quantity: o.quantity,
      uom: o.uom,
      requestedDate: o.requestedDate,
      promisedDate: o.approvedDate ?? o.proposedDate ?? '-',
      plant: o.plant,
      status: o.status,
    })),
  );
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const [custRes, ordRes] = await Promise.all([
          apiClient.get<{ items?: any[] }>('/sales/customers').catch(() => ({ items: [] })),
          apiClient.get<{ items?: any[] }>('/sales/orders?includeDrafts=true').catch(() => ({ items: [] })),
        ]);
        if (!active) return;

        if (custRes.items && custRes.items.length > 0) {
          const mappedCusts: ExtendedCustomer[] = custRes.items.map((c, idx) => {
            const seedMatch = SEED_CUSTOMERS.find((s) => s.id === (c.customer_id || c.id));
            return {
              id: c.customer_id || c.id,
              name: c.name || seedMatch?.name || 'Customer',
              customerType: (c.type as CustomerType) || seedMatch?.customerType || 'OEM',
              industry: seedMatch?.industry || 'Precision Manufacturing',
              gstin: c.gstin || seedMatch?.gstin || '33AABCA0000A1Z1',
              contactPerson: c.contact || seedMatch?.contactPerson || 'Primary Contact',
              email: c.email || seedMatch?.email || 'orders@customer.in',
              phone: c.phone || seedMatch?.phone || '+91 44 0000 0000',
              paymentTerms: c.paymentTerms || seedMatch?.paymentTerms || 'Net 30',
              deliveryLocation: c.deliveryLocation || seedMatch?.deliveryLocation || 'Chennai, TN',
              shipToAddresses: seedMatch?.shipToAddresses || [c.deliveryLocation || 'Registered Plant'],
              status: (c.status as 'Active' | 'On Hold') || 'Active',
              contacts: seedMatch?.contacts || [
                {
                  name: c.contact || 'Primary Contact',
                  email: c.email || 'orders@customer.in',
                  phone: c.phone || '+91 44 0000 0000',
                  department: 'Procurement',
                  primary: true,
                },
              ],
              addresses: seedMatch?.addresses || [
                {
                  address: c.deliveryLocation || 'Registered Plant',
                  city: (c.deliveryLocation || 'Chennai, TN').split(',')[0]?.trim() || 'Chennai',
                  state: (c.deliveryLocation || 'Chennai, TN').split(',')[1]?.trim() || 'TN',
                  pin: idx === 0 ? '602105' : '600001',
                  preferred: true,
                },
              ],
              creditLimit: seedMatch?.creditLimit || '₹2.0 Cr',
              currency: 'INR',
              taxInfo: `GSTIN ${c.gstin || seedMatch?.gstin || '33AABCA0000A1Z1'} • Regular`,
              documents: seedMatch?.documents || [],
            };
          });
          setCustomers(mappedCusts);
        }

        if (ordRes.items && ordRes.items.length > 0) {
          const mappedOrders = ordRes.items.map((o) => ({
            id: o.order_id || o.id,
            salesOrderNumber: o.salesOrderNumber || (o.isDraftProposal ? null : o.order_id),
            poNumber: o.poNumber || o.order_id,
            customerId: o.customer_id || o.customerId || '',
            customerName: o.customerName || 'Customer',
            material: o.material || o.materialCode || 'Component Assembly',
            quantity: Number(o.totalQty ?? o.quantity ?? 100),
            uom: o.uom || 'PCS',
            requestedDate: o.requestedDate || '-',
            promisedDate: o.promisedDate || '-',
            plant: o.plant_id || o.plant || 'P01',
            status: o.status || 'PENDING_VALIDATION',
          }));
          setOrders(mappedOrders);
        }
      } catch {
        // Keep seeded fallback on transient error
      }
    };
    void load();
    return () => {
      active = false;
    };
  }, []);

  // Add / Edit Customer
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [formName, setFormName] = useState('');
  const [formType, setFormType] = useState<CustomerType>('OEM');
  const [formGstin, setFormGstin] = useState('');
  const [formTerms, setFormTerms] = useState('Net 30');

  // Add Contact / Address inside profile
  const [newContactName, setNewContactName] = useState('');
  const [newContactEmail, setNewContactEmail] = useState('');
  const [newAddr, setNewAddr] = useState('');
  const [newCity, setNewCity] = useState('');

  const selected = customers.find((c) => c.id === selectedId) ?? null;

  const filtered = useMemo(() => {
    return customers.filter((c) => {
      const mSearch =
        !search ||
        c.name.toLowerCase().includes(search.toLowerCase()) ||
        c.id.toLowerCase().includes(search.toLowerCase()) ||
        c.gstin.toLowerCase().includes(search.toLowerCase());
      const mType = typeFilter === 'ALL' || c.customerType === typeFilter;
      const mStatus = statusFilter === 'ALL' || c.status === statusFilter;
      return mSearch && mType && mStatus;
    });
  }, [customers, search, typeFilter, statusFilter]);

  const handleSaveCustomer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formName.trim()) return;
    const payload = {
      name: formName.trim(),
      type: formType,
      gstin: formGstin.trim() || '33AABCU0000A1Z1',
      contact: 'Sales Contact',
      email: 'orders@customer.com',
      phone: '+91 44 0000 0000',
      paymentTerms: formTerms,
      deliveryLocation: 'Chennai, TN',
    };
    try {
      if (editingId) {
        const current = customers.find((c) => c.id === editingId);
        const res = await apiClient.patch<{ ok: boolean; customer: any }>(
          `/sales/customers/${encodeURIComponent(editingId)}`,
          {
            ...payload,
            contact: current?.contactPerson || payload.contact,
            email: current?.email || payload.email,
            phone: current?.phone || payload.phone,
            deliveryLocation: current?.deliveryLocation || payload.deliveryLocation,
          },
        );
        const saved = res?.customer;
        setCustomers((prev) =>
          prev.map((c) =>
            c.id === editingId
              ? {
                  ...c,
                  name: saved?.name ?? payload.name,
                  customerType: (saved?.type as any) ?? formType,
                  gstin: saved?.gstin ?? payload.gstin,
                  paymentTerms: saved?.paymentTerms ?? formTerms,
                }
              : c,
          ),
        );
      } else {
        const res = await apiClient.post<{ ok: boolean; customer: any }>('/sales/customers', payload);
        const saved = res?.customer;
        const created: ExtendedCustomer = {
          ...SEED_CUSTOMERS[0],
          id: saved?.customer_id || saved?.id || `CUST-${1000 + customers.length + 1}`,
          name: saved?.name || payload.name,
          customerType: (saved?.type as any) || formType,
          gstin: saved?.gstin || payload.gstin,
          contactPerson: saved?.contact || payload.contact,
          email: saved?.email || payload.email,
          phone: saved?.phone || payload.phone,
          paymentTerms: saved?.paymentTerms || formTerms,
          deliveryLocation: saved?.deliveryLocation || payload.deliveryLocation,
          status: 'Active',
        };
        setCustomers((prev) => [created, ...prev]);
      }
      setShowForm(false);
      setEditingId(null);
      setFormName('');
      setFormGstin('');
    } catch (err) {
      window.alert(err instanceof Error ? err.message : 'Failed to save customer.');
    }
  };

  const handleDeleteCustomer = async (c: ExtendedCustomer) => {
    if (!window.confirm(`Delete customer ${c.name} (${c.id})?`)) return;
    try {
      await apiClient.delete(`/sales/customers/${encodeURIComponent(c.id)}`);
      setCustomers((prev) => prev.filter((item) => item.id !== c.id));
      if (selectedId === c.id) setSelectedId(null);
    } catch (err) {
      window.alert(err instanceof Error ? err.message : 'Failed to delete customer.');
    }
  };

  if (selected) {
    const customerOrders = orders.filter(
      (o) =>
        o.customerId === selected.id ||
        o.customerName.toLowerCase() === selected.name.toLowerCase(),
    );
    const confirmedCount = customerOrders.filter((o) => o.status.toUpperCase() === 'CONFIRMED').length;
    const inProgressCount = customerOrders.filter(
      (o) => !['CONFIRMED', 'ON_HOLD', 'REJECTED', 'VALIDATION_HOLD'].includes(o.status.toUpperCase()),
    ).length;
    const holdCount = customerOrders.filter((o) =>
      ['ON_HOLD', 'REJECTED', 'VALIDATION_HOLD'].includes(o.status.toUpperCase()),
    ).length;

    return (
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <Button size="sm" variant="secondary" onClick={() => setSelectedId(null)}>
              <ArrowLeft className="w-3.5 h-3.5 mr-1" />
              Back to Customers
            </Button>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-bold text-[var(--text-primary)]">{selected.name}</h1>
                <Badge variant="neutral">{selected.id}</Badge>
                <Badge variant="blue">{selected.customerType}</Badge>
                <Badge variant={selected.status === 'Active' ? 'green' : 'neutral'}>{selected.status}</Badge>
              </div>
              <p className="text-xs text-[var(--text-muted)]">
                {selected.industry} • {selected.deliveryLocation}
              </p>
            </div>
          </div>
          <Button size="sm" variant="primary" onClick={() => navigate('/app/sales/orders/new')}>
            <Plus className="w-3.5 h-3.5 mr-1" />
            Create Order for Customer
          </Button>
        </div>

        {/* Summary KPI Strip */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          <Card className="p-3.5">
            <div className="text-[var(--text-muted)]">Total Orders</div>
            <div className="text-xl font-bold text-[var(--text-primary)]">{customerOrders.length}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[var(--text-muted)]">Confirmed Orders</div>
            <div className="text-xl font-bold text-emerald-600">{confirmedCount}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[var(--text-muted)]">In Progress / Approvals</div>
            <div className="text-xl font-bold text-amber-600">{inProgressCount}</div>
          </Card>
          <Card className="p-3.5">
            <div className="text-[var(--text-muted)]">On Hold / Action Needed</div>
            <div className="text-xl font-bold text-rose-600">{holdCount}</div>
          </Card>
        </div>

        {/* All Customer Information */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 text-xs">
          <Card className="p-4 space-y-2.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
              <Building2 className="w-4 h-4 text-purple-600" />
              Company &amp; Commercial Info
            </h2>
            <div className="grid grid-cols-2 gap-2 pt-1">
              <div><div className="text-[var(--text-muted)]">Customer ID</div><div className="font-mono font-medium">{selected.id}</div></div>
              <div><div className="text-[var(--text-muted)]">GSTIN</div><div className="font-mono font-medium">{selected.gstin}</div></div>
              <div><div className="text-[var(--text-muted)]">Payment Terms</div><div className="font-medium">{selected.paymentTerms}</div></div>
              <div><div className="text-[var(--text-muted)]">Credit Limit</div><div className="font-medium">{selected.creditLimit}</div></div>
              <div><div className="text-[var(--text-muted)]">Currency</div><div className="font-medium">{selected.currency}</div></div>
              <div><div className="text-[var(--text-muted)]">Category</div><div className="font-medium">{selected.customerType}</div></div>
            </div>
            <div className="pt-2 border-t border-[var(--border-subtle)] text-[11px] text-[var(--text-muted)]">
              {selected.taxInfo}
            </div>
          </Card>

          <Card className="p-4 space-y-2.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
              <Mail className="w-4 h-4 text-purple-600" />
              Contacts ({selected.contacts.length})
            </h2>
            <div className="space-y-2">
              {selected.contacts.map((ct, i) => (
                <div key={i} className="p-2.5 rounded border border-[var(--border-subtle)] space-y-0.5">
                  <div className="font-medium text-[var(--text-primary)] flex items-center justify-between">
                    <span>{ct.name}</span>
                    {ct.primary && <Badge variant="green" size="sm">Primary</Badge>}
                  </div>
                  <div className="text-[var(--text-secondary)]">{ct.department}</div>
                  <div className="text-[var(--text-muted)] flex items-center gap-2">
                    <span className="font-mono">{ct.email}</span>
                    <span>•</span>
                    <span className="inline-flex items-center gap-1"><Phone className="w-3 h-3" />{ct.phone}</span>
                  </div>
                </div>
              ))}
            </div>
            <div className="flex gap-2 pt-1">
              <input
                placeholder="Name"
                className="flex-1 px-2 py-1 rounded border border-[var(--border-subtle)]"
                value={newContactName}
                onChange={(e) => setNewContactName(e.target.value)}
              />
              <input
                placeholder="Email"
                className="flex-1 px-2 py-1 rounded border border-[var(--border-subtle)]"
                value={newContactEmail}
                onChange={(e) => setNewContactEmail(e.target.value)}
              />
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  if (!newContactName.trim()) return;
                  setCustomers((prev) =>
                    prev.map((c) =>
                      c.id === selected.id
                        ? {
                            ...c,
                            contacts: [
                              ...c.contacts,
                              {
                                name: newContactName.trim(),
                                email: newContactEmail.trim() || 'contact@customer.in',
                                phone: '+91 44 0000 0000',
                                department: 'Sales',
                                primary: false,
                              },
                            ],
                          }
                        : c,
                    ),
                  );
                  setNewContactName('');
                  setNewContactEmail('');
                }}
              >
                Add
              </Button>
            </div>
          </Card>

          <Card className="p-4 space-y-2.5">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
              <MapPin className="w-4 h-4 text-purple-600" />
              Delivery Addresses ({selected.addresses.length})
            </h2>
            <div className="space-y-2">
              {selected.addresses.map((ad, i) => (
                <div key={i} className="p-2.5 rounded border border-[var(--border-subtle)] space-y-0.5">
                  <div className="font-medium text-[var(--text-primary)] flex items-center justify-between">
                    <span>{ad.address}</span>
                    {ad.preferred && <Badge variant="blue" size="sm">Preferred</Badge>}
                  </div>
                  <div className="text-[var(--text-muted)]">
                    {ad.city}, {ad.state} — {ad.pin}
                  </div>
                </div>
              ))}
            </div>
            <div className="flex gap-2 pt-1">
              <input
                placeholder="Address"
                className="flex-1 px-2 py-1 rounded border border-[var(--border-subtle)]"
                value={newAddr}
                onChange={(e) => setNewAddr(e.target.value)}
              />
              <input
                placeholder="City"
                className="w-24 px-2 py-1 rounded border border-[var(--border-subtle)]"
                value={newCity}
                onChange={(e) => setNewCity(e.target.value)}
              />
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  if (!newAddr.trim()) return;
                  setCustomers((prev) =>
                    prev.map((c) =>
                      c.id === selected.id
                        ? {
                            ...c,
                            addresses: [
                              ...c.addresses,
                              { address: newAddr.trim(), city: newCity.trim() || 'Chennai', state: 'TN', pin: '600001', preferred: false },
                            ],
                          }
                        : c,
                    ),
                  );
                  setNewAddr('');
                  setNewCity('');
                }}
              >
                Add
              </Button>
            </div>
          </Card>
        </div>

        {/* Orders Related to Customer + Short Status Indication */}
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[var(--text-primary)] flex items-center gap-1.5">
              <PackageCheck className="w-4 h-4 text-purple-600" />
              Customer Orders ({customerOrders.length})
            </h2>
            <Button size="sm" variant="secondary" onClick={() => navigate('/app/sales/orders')}>
              Open Order Book
            </Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                <tr>
                  <th className="py-2 pr-3">Order / Proposal</th>
                  <th className="py-2 pr-3">PO Number</th>
                  <th className="py-2 pr-3">Material</th>
                  <th className="py-2 pr-3">Qty</th>
                  <th className="py-2 pr-3">Plant</th>
                  <th className="py-2 pr-3">Requested</th>
                  <th className="py-2 pr-3">Promised</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {customerOrders.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="py-6 text-center text-[var(--text-muted)]">
                      No orders found for {selected.name}.
                    </td>
                  </tr>
                ) : (
                  customerOrders.map((o) => {
                    const shortStatus = getShortOrderStatus(o.status);
                    return (
                      <tr key={o.id} className="hover:bg-[var(--bg-surface-hover)]">
                        <td className="py-2.5 pr-3 font-mono font-semibold text-[var(--text-primary)]">
                          {o.salesOrderNumber || o.id}
                        </td>
                        <td className="py-2.5 pr-3 font-mono">{o.poNumber}</td>
                        <td className="py-2.5 pr-3 max-w-[220px] truncate">{o.material}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap">{o.quantity.toLocaleString()} {o.uom}</td>
                        <td className="py-2.5 pr-3 font-mono">{o.plant}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap">{o.requestedDate}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap">{o.promisedDate}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap">
                          <Badge variant={shortStatus.variant}>{shortStatus.label}</Badge>
                        </td>
                        <td className="py-2.5 text-right whitespace-nowrap">
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => navigate(`/app/sales/orders/${o.id}`)}
                          >
                            View
                          </Button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Building2 className="w-5 h-5 text-[var(--accent-primary)]" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Customer Management</h1>
          <Badge variant="neutral">{filtered.length} Customers</Badge>
        </div>
        <Button
          size="sm"
          variant="primary"
          onClick={() => {
            setEditingId(null);
            setFormName('');
            setFormGstin('');
            setShowForm((v) => !v);
          }}
        >
          <Plus className="w-3.5 h-3.5 mr-1.5" />
          Add Customer
        </Button>
      </div>

      {showForm && (
        <Card className="p-4">
          <form onSubmit={handleSaveCustomer} className="grid grid-cols-1 md:grid-cols-5 gap-3 items-end text-xs">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer Name</label>
              <input
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={formName}
                onChange={(e) => setFormName(e.target.value)}
                required
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer Type</label>
              <select
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={formType}
                onChange={(e) => setFormType(e.target.value as CustomerType)}
              >
                <option value="OEM">OEM</option>
                <option value="Distributor">Distributor</option>
                <option value="Dealer">Dealer</option>
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">GSTIN</label>
              <input
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={formGstin}
                onChange={(e) => setFormGstin(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Payment Terms</label>
              <input
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={formTerms}
                onChange={(e) => setFormTerms(e.target.value)}
              />
            </div>
            <div className="flex gap-2">
              <Button type="submit" size="sm" variant="primary">
                {editingId ? 'Update' : 'Save'}
              </Button>
              <Button type="button" size="sm" variant="secondary" onClick={() => setShowForm(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {/* A. Customer Directory */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap gap-3">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="w-4 h-4 absolute left-3 top-2.5 text-[var(--text-muted)]" />
            <input
              placeholder="Search by customer ID, name, or GSTIN..."
              className="w-full pl-9 pr-3 py-1.5 text-sm rounded-lg border border-[var(--border-subtle)]"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            className="px-3 py-1.5 text-sm rounded-lg border border-[var(--border-subtle)]"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
          >
            <option value="ALL">All Types</option>
            <option value="OEM">OEM</option>
            <option value="Distributor">Distributor</option>
            <option value="Dealer">Dealer</option>
          </select>
          <select
            className="px-3 py-1.5 text-sm rounded-lg border border-[var(--border-subtle)]"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="ALL">All Statuses</option>
            <option value="Active">Active</option>
            <option value="Inactive">Inactive</option>
          </select>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
              <tr>
                <th className="py-2 pr-3">Customer ID</th>
                <th className="py-2 pr-3">Customer Name</th>
                <th className="py-2 pr-3">Customer Type</th>
                <th className="py-2 pr-3">GSTIN</th>
                <th className="py-2 pr-3">Contact Person</th>
                <th className="py-2 pr-3">Email</th>
                <th className="py-2 pr-3">Phone</th>
                <th className="py-2 pr-3">Payment Terms</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => {
                    setSelectedId(c.id);
                  }}
                  className="hover:bg-[var(--bg-surface-hover)] cursor-pointer"
                >
                  <td className="py-2.5 pr-3 font-mono">{c.id}</td>
                  <td className="py-2.5 pr-3 font-medium text-[var(--text-primary)]">{c.name}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant="blue">{c.customerType}</Badge>
                  </td>
                  <td className="py-2.5 pr-3 font-mono">{c.gstin}</td>
                  <td className="py-2.5 pr-3">{c.contactPerson}</td>
                  <td className="py-2.5 pr-3">{c.email}</td>
                  <td className="py-2.5 pr-3">{c.phone}</td>
                  <td className="py-2.5 pr-3">{c.paymentTerms}</td>
                  <td className="py-2.5 pr-3">
                    <Badge variant={c.status === 'Active' ? 'green' : 'neutral'}>{c.status}</Badge>
                  </td>
                  <td className="py-2.5 flex gap-1.5" onClick={(e) => e.stopPropagation()}>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        setSelectedId(c.id);
                      }}
                    >
                      Profile
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        setEditingId(c.id);
                        setFormName(c.name);
                        setFormType(c.customerType);
                        setFormGstin(c.gstin);
                        setFormTerms(c.paymentTerms);
                        setShowForm(true);
                      }}
                    >
                      <Edit3 className="w-3.5 h-3.5" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      title="Delete customer"
                      onClick={() => void handleDeleteCustomer(c)}
                    >
                      <Trash2 className="w-3.5 h-3.5 text-rose-600" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
};
