import React, { useState } from 'react';
import { FilePlus2, Plus, Save, Send, ShieldAlert, Trash2 } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { useRouter } from '@/core/router/RouterContext';
import { INITIAL_CUSTOMERS } from './salesService';

interface OrderLine {
  itemNumber: number;
  materialCode: string;
  description: string;
  quantity: number;
  unit: string;
  unitPrice: number;
  requestedDate: string;
}

const STEPS = [
  '1. Customer Information',
  '2. Product / Order Details',
  '3. Commercial & Delivery Details',
  '4. Review & Submit',
];

export const CreateOrderView: React.FC = () => {
  const { navigate } = useRouter();
  const [step, setStep] = useState(0);

  // Step 1
  const [customerId, setCustomerId] = useState(INITIAL_CUSTOMERS[0].id);
  const [poNumber, setPoNumber] = useState('');
  const [poDate, setPoDate] = useState('2026-12-09');
  const [contactPerson, setContactPerson] = useState(INITIAL_CUSTOMERS[0].contactPerson);
  const [customerEmail, setCustomerEmail] = useState(INITIAL_CUSTOMERS[0].email);
  const [deliveryAddress, setDeliveryAddress] = useState(INITIAL_CUSTOMERS[0].shipToAddresses[0]);
  const [plant, setPlant] = useState<'P01' | 'P02'>('P01');

  // Step 2
  const [lines, setLines] = useState<OrderLine[]>([
    {
      itemNumber: 10,
      materialCode: 'SKU-BCP-400',
      description: 'Back-Case Panel Assembly',
      quantity: 1000,
      unit: 'EA',
      unitPrice: 420,
      requestedDate: '2026-12-24',
    },
  ]);

  // Step 3
  const [paymentTerms, setPaymentTerms] = useState(INITIAL_CUSTOMERS[0].paymentTerms);
  const [currency, setCurrency] = useState('INR');
  const [priority, setPriority] = useState('Standard');
  const [incoterms, setIncoterms] = useState('DAP');
  const [shippingInstructions, setShippingInstructions] = useState('');
  const [requiredDocs, setRequiredDocs] = useState('Test Certificate, Packing List');
  const [remarks, setRemarks] = useState('');
  const [uploadedPo, setUploadedPo] = useState<string | null>(null);

  const [banner, setBanner] = useState<string | null>(null);

  const customer = INITIAL_CUSTOMERS.find((c) => c.id === customerId) ?? INITIAL_CUSTOMERS[0];
  const totalQty = lines.reduce((s, l) => s + (Number(l.quantity) || 0), 0);
  const totalValue = lines.reduce(
    (s, l) => s + (Number(l.quantity) || 0) * (Number(l.unitPrice) || 0),
    0,
  );

  const missingFields: string[] = [];
  if (!poNumber.trim()) missingFields.push('Customer PO Number');
  if (lines.some((l) => !l.materialCode.trim() || l.quantity <= 0)) {
    missingFields.push('Valid Material Code & Quantity on all lines');
  }

  return (
    <div className="space-y-5 max-w-6xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <FilePlus2 className="w-5 h-5 text-purple-600" />
          <h1 className="text-xl font-bold text-[var(--text-primary)]">Create New Order</h1>
        </div>
        <Badge variant="neutral">Step {step + 1} of 4</Badge>
      </div>

      {/* Stepper */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        {STEPS.map((label, idx) => (
          <button
            key={label}
            onClick={() => setStep(idx)}
            className={`p-2.5 rounded-lg border text-left text-xs font-medium ${
              step === idx
                ? 'border-purple-600 bg-purple-600 text-white'
                : idx < step
                  ? 'border-emerald-300 bg-emerald-50 text-emerald-900'
                  : 'border-[var(--border-subtle)] text-[var(--text-secondary)]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-300 bg-emerald-50 text-xs text-emerald-900">
          {banner}
        </Card>
      )}

      <Card className="p-5 space-y-4">
        {step === 0 && (
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer Selection</label>
              <select
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={customerId}
                onChange={(e) => {
                  const c = INITIAL_CUSTOMERS.find((x) => x.id === e.target.value);
                  setCustomerId(e.target.value);
                  if (c) {
                    setContactPerson(c.contactPerson);
                    setCustomerEmail(c.email);
                    setDeliveryAddress(c.shipToAddresses[0] ?? '');
                    setPaymentTerms(c.paymentTerms);
                  }
                }}
              >
                {INITIAL_CUSTOMERS.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer ID (Auto)</label>
              <input
                readOnly
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)] bg-slate-50 font-mono"
                value={customerId}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer PO Number *</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                placeholder="e.g. APX/PO/2026/8850"
                value={poNumber}
                onChange={(e) => setPoNumber(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">PO Date</label>
              <input
                type="date"
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={poDate}
                onChange={(e) => setPoDate(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Contact Person</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={contactPerson}
                onChange={(e) => setContactPerson(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Customer Email</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={customerEmail}
                onChange={(e) => setCustomerEmail(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Plant Selection</label>
              <select
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={plant}
                onChange={(e) => setPlant(e.target.value as 'P01' | 'P02')}
              >
                <option value="P01">Plant P01 — Chennai</option>
                <option value="P02">Plant P02 — Noida</option>
              </select>
            </div>
            <div className="md:col-span-4">
              <label className="block text-[var(--text-muted)] mb-1">Delivery Address</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={deliveryAddress}
                onChange={(e) => setDeliveryAddress(e.target.value)}
              />
            </div>
          </div>
        )}

        {step === 1 && (
          <div className="space-y-3">
            <div className="flex justify-between items-center">
              <h2 className="text-sm font-semibold text-[var(--text-primary)]">Order Line Items</h2>
              <Button
                size="sm"
                variant="secondary"
                onClick={() =>
                  setLines((prev) => [
                    ...prev,
                    {
                      itemNumber: (prev.length + 1) * 10,
                      materialCode: '',
                      description: '',
                      quantity: 100,
                      unit: 'EA',
                      unitPrice: 0,
                      requestedDate: '2026-12-28',
                    },
                  ])
                }
              >
                <Plus className="w-3.5 h-3.5 mr-1" />
                Add Line
              </Button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
                  <tr>
                    <th className="py-2 pr-2">Item #</th>
                    <th className="py-2 pr-2">Material Code</th>
                    <th className="py-2 pr-2">Product Description</th>
                    <th className="py-2 pr-2">Quantity</th>
                    <th className="py-2 pr-2">Unit</th>
                    <th className="py-2 pr-2">Unit Price</th>
                    <th className="py-2 pr-2">Total Amount</th>
                    <th className="py-2 pr-2">Requested Date</th>
                    <th className="py-2"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-subtle)]">
                  {lines.map((l, idx) => (
                    <tr key={l.itemNumber}>
                      <td className="py-2 pr-2 font-mono">{l.itemNumber}</td>
                      <td className="py-2 pr-2">
                        <input
                          className="w-28 px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.materialCode}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, materialCode: e.target.value } : x,
                              ),
                            )
                          }
                        />
                      </td>
                      <td className="py-2 pr-2">
                        <input
                          className="w-40 px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.description}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, description: e.target.value } : x,
                              ),
                            )
                          }
                        />
                      </td>
                      <td className="py-2 pr-2">
                        <input
                          type="number"
                          className="w-20 px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.quantity}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, quantity: Number(e.target.value) || 0 } : x,
                              ),
                            )
                          }
                        />
                      </td>
                      <td className="py-2 pr-2">
                        <input
                          className="w-16 px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.unit}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, unit: e.target.value } : x)),
                            )
                          }
                        />
                      </td>
                      <td className="py-2 pr-2">
                        <input
                          type="number"
                          className="w-20 px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.unitPrice}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, unitPrice: Number(e.target.value) || 0 } : x,
                              ),
                            )
                          }
                        />
                      </td>
                      <td className="py-2 pr-2 font-medium">
                        {currency} {(l.quantity * l.unitPrice).toLocaleString()}
                      </td>
                      <td className="py-2 pr-2">
                        <input
                          type="date"
                          className="px-2 py-1 rounded border border-[var(--border-subtle)]"
                          value={l.requestedDate}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) =>
                                i === idx ? { ...x, requestedDate: e.target.value } : x,
                              ),
                            )
                          }
                        />
                      </td>
                      <td className="py-2">
                        {lines.length > 1 && (
                          <button
                            onClick={() => setLines((prev) => prev.filter((_, i) => i !== idx))}
                            className="text-rose-600"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Payment Terms</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={paymentTerms}
                onChange={(e) => setPaymentTerms(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Currency</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Delivery Priority</label>
              <select
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
              >
                <option value="Standard">Standard</option>
                <option value="Urgent">Urgent</option>
                <option value="Expedited">Expedited</option>
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Incoterms</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={incoterms}
                onChange={(e) => setIncoterms(e.target.value)}
              />
            </div>
            <div className="md:col-span-2">
              <label className="block text-[var(--text-muted)] mb-1">Required Documentation</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={requiredDocs}
                onChange={(e) => setRequiredDocs(e.target.value)}
              />
            </div>
            <div className="md:col-span-3">
              <label className="block text-[var(--text-muted)] mb-1">Shipping Instructions</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={shippingInstructions}
                onChange={(e) => setShippingInstructions(e.target.value)}
              />
            </div>
            <div className="md:col-span-3">
              <label className="block text-[var(--text-muted)] mb-1">Customer Remarks</label>
              <input
                className="w-full px-3 py-2 rounded-lg border border-[var(--border-subtle)]"
                value={remarks}
                onChange={(e) => setRemarks(e.target.value)}
              />
            </div>
            <div className="md:col-span-3">
              <label className="block text-[var(--text-muted)] mb-1">Upload Customer PO</label>
              <input
                type="file"
                onChange={(e) => setUploadedPo(e.target.files?.[0]?.name ?? null)}
              />
            </div>
          </div>
        )}

        {step === 3 && (
          <div className="space-y-3 text-xs">
            {missingFields.length > 0 && (
              <div className="p-3 rounded-lg border border-amber-300 bg-amber-50/70 text-amber-900 flex items-center gap-2">
                <ShieldAlert className="w-4 h-4 text-amber-600 shrink-0" />
                Missing / Validation Warning: {missingFields.join(', ')}
              </div>
            )}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div>
                <div className="text-[var(--text-muted)]">Customer</div>
                <div className="font-semibold">
                  {customer.name} ({customerId})
                </div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">PO Number &amp; Plant</div>
                <div className="font-semibold">
                  {poNumber || 'Not entered'} • {plant}
                </div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Total Quantity</div>
                <div className="font-semibold">{totalQty.toLocaleString()}</div>
              </div>
              <div>
                <div className="text-[var(--text-muted)]">Total Value</div>
                <div className="font-semibold">
                  {currency} {totalValue.toLocaleString()}
                </div>
              </div>
            </div>
            <div>
              <div className="text-[var(--text-muted)] mb-1">Uploaded PO</div>
              <div className="font-medium">{uploadedPo ?? 'None attached'}</div>
            </div>
          </div>
        )}

        {/* Navigation & Action Buttons */}
        <div className="flex flex-wrap justify-between gap-2 pt-3 border-t border-[var(--border-subtle)]">
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="secondary"
              onClick={() =>
                setBanner(
                  `Saved draft for ${customer.name} (${poNumber || 'No PO'}). Feasibility agents were NOT triggered.`,
                )
              }
            >
              <Save className="w-3.5 h-3.5 mr-1.5" />
              Save as Draft
            </Button>
            <Button size="sm" variant="ghost" onClick={() => navigate('/app/sales/orders')}>
              Cancel
            </Button>
          </div>
          <div className="flex gap-2">
            {step > 0 && (
              <Button size="sm" variant="secondary" onClick={() => setStep((s) => s - 1)}>
                Previous
              </Button>
            )}
            {step < 3 ? (
              <Button size="sm" variant="primary" onClick={() => setStep((s) => s + 1)}>
                Next
              </Button>
            ) : (
              <Button
                size="sm"
                variant="primary"
                disabled={missingFields.length > 0}
                onClick={() => navigate('/app/sales/validation')}
              >
                <Send className="w-3.5 h-3.5 mr-1.5" />
                Submit Order
              </Button>
            )}
          </div>
        </div>
      </Card>
    </div>
  );
};
