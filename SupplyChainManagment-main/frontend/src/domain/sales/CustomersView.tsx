import React, { useMemo, useState } from 'react';
import { Building2, Edit3, Plus, Search } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { Drawer } from '@/components/drawer/Drawer';
import { useRouter } from '@/core/router/RouterContext';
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

const PROFILE_TABS = [
  'Overview',
  'Contacts',
  'Delivery Addresses',
  'Commercial Information',
  'Order History',
] as const;

export const CustomersView: React.FC = () => {
  const { navigate } = useRouter();
  const [customers, setCustomers] = useState<ExtendedCustomer[]>(SEED_CUSTOMERS);
  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('ALL');
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [tab, setTab] = useState<(typeof PROFILE_TABS)[number]>('Overview');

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

  const handleSaveCustomer = (e: React.FormEvent) => {
    e.preventDefault();
    if (!formName.trim()) return;
    if (editingId) {
      setCustomers((prev) =>
        prev.map((c) =>
          c.id === editingId
            ? { ...c, name: formName.trim(), customerType: formType, gstin: formGstin || c.gstin, paymentTerms: formTerms }
            : c,
        ),
      );
    } else {
      const created: ExtendedCustomer = {
        ...SEED_CUSTOMERS[0],
        id: `CUST-${1000 + customers.length + 1}`,
        name: formName.trim(),
        customerType: formType,
        gstin: formGstin.trim() || '33AABCU0000A1Z1',
        paymentTerms: formTerms,
        status: 'Active',
      };
      setCustomers((prev) => [created, ...prev]);
    }
    setShowForm(false);
    setEditingId(null);
    setFormName('');
    setFormGstin('');
  };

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
                    setTab('Overview');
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
                        setTab('Overview');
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
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {/* B. Customer Profile Drawer with 5 Tabs */}
      <Drawer
        isOpen={Boolean(selected)}
        onClose={() => setSelectedId(null)}
        title={selected ? `${selected.name} (${selected.id})` : 'Customer Profile'}
      >
        {selected && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-1 border-b border-[var(--border-subtle)] pb-2">
              {PROFILE_TABS.map((t) => (
                <button
                  key={t}
                  onClick={() => setTab(t)}
                  className={`px-2.5 py-1 rounded text-xs font-medium ${
                    tab === t
                      ? 'bg-[var(--accent-primary)] text-white'
                      : 'text-[var(--text-secondary)] hover:bg-[var(--bg-surface-hover)]'
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>

            {tab === 'Overview' && (
              <div className="space-y-2">
                <div><strong>Customer ID:</strong> {selected.id}</div>
                <div><strong>Company Name:</strong> {selected.name}</div>
                <div><strong>GSTIN:</strong> {selected.gstin}</div>
                <div><strong>Customer Category:</strong> {selected.customerType} ({selected.industry})</div>
                <div><strong>Account Status:</strong> {selected.status}</div>
              </div>
            )}

            {tab === 'Contacts' && (
              <div className="space-y-3">
                {selected.contacts.map((ct, i) => (
                  <div key={i} className="p-2.5 rounded border border-[var(--border-subtle)]">
                    <div className="font-medium text-[var(--text-primary)]">
                      {ct.name} {ct.primary && <Badge variant="green">Primary</Badge>}
                    </div>
                    <div className="text-[var(--text-muted)]">
                      {ct.department} • {ct.email} • {ct.phone}
                    </div>
                  </div>
                ))}
                <div className="pt-2 border-t border-[var(--border-subtle)] space-y-2">
                  <div className="font-semibold">Add Contact</div>
                  <input
                    placeholder="Contact Name"
                    className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)]"
                    value={newContactName}
                    onChange={(e) => setNewContactName(e.target.value)}
                  />
                  <input
                    placeholder="Email"
                    className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)]"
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
                    Add Contact
                  </Button>
                </div>
              </div>
            )}

            {tab === 'Delivery Addresses' && (
              <div className="space-y-3">
                {selected.addresses.map((a, i) => (
                  <div key={i} className="p-2.5 rounded border border-[var(--border-subtle)]">
                    <div className="font-medium text-[var(--text-primary)]">
                      {a.address} {a.preferred && <Badge variant="blue">Preferred</Badge>}
                    </div>
                    <div className="text-[var(--text-muted)]">
                      {a.city}, {a.state} — {a.pin}
                    </div>
                  </div>
                ))}
                <div className="pt-2 border-t border-[var(--border-subtle)] space-y-2">
                  <div className="font-semibold">Add Delivery Address</div>
                  <input
                    placeholder="Ship-to Address"
                    className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)]"
                    value={newAddr}
                    onChange={(e) => setNewAddr(e.target.value)}
                  />
                  <input
                    placeholder="City"
                    className="w-full px-2.5 py-1.5 rounded border border-[var(--border-subtle)]"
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
                                  {
                                    address: newAddr.trim(),
                                    city: newCity.trim() || 'Chennai',
                                    state: 'TN',
                                    pin: '600001',
                                    preferred: false,
                                  },
                                ],
                              }
                            : c,
                        ),
                      );
                      setNewAddr('');
                      setNewCity('');
                    }}
                  >
                    Add Delivery Address
                  </Button>
                </div>
              </div>
            )}

            {tab === 'Commercial Information' && (
              <div className="space-y-2">
                <div><strong>Payment Terms:</strong> {selected.paymentTerms}</div>
                <div><strong>Credit Limit:</strong> {selected.creditLimit}</div>
                <div><strong>Currency:</strong> {selected.currency}</div>
                <div><strong>Tax Information:</strong> {selected.taxInfo}</div>
              </div>
            )}

            {tab === 'Order History' && (
              <div className="space-y-2.5">
                {INITIAL_ORDERS.filter((o) => o.customerId === selected.id).map((o) => (
                  <div key={o.id} className="p-2.5 rounded border border-[var(--border-subtle)] space-y-1">
                    <div className="flex justify-between font-medium">
                      <span>{o.poNumber} ({o.id})</span>
                      <Badge variant="neutral">{o.status}</Badge>
                    </div>
                    <div className="text-[var(--text-muted)]">
                      Qty: {o.quantity.toLocaleString()} {o.uom} • Req: {o.requestedDate} • Conf:{' '}
                      {o.approvedDate ?? 'Pending'}
                    </div>
                  </div>
                ))}
                <Button size="sm" variant="primary" onClick={() => navigate('/app/sales/orders')}>
                  View Customer Orders
                </Button>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
};
