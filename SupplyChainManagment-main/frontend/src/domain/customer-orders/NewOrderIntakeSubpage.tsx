import React, { useState } from 'react';
import { ArrowLeft, Plus, Trash2, Upload, CheckCircle2, AlertCircle } from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import {
  CustomerOrder,
  CUSTOMERS,
  OrderLineItem,
  PLANTS,
  PRODUCTS,
} from './customerOrderStore';

interface NewOrderIntakeSubpageProps {
  existingOrders: CustomerOrder[];
  onBack: () => void;
  onCreateOrder: (order: CustomerOrder) => void;
}

export const NewOrderIntakeSubpage: React.FC<NewOrderIntakeSubpageProps> = ({
  existingOrders,
  onBack,
  onCreateOrder,
}) => {
  const [customerId, setCustomerId] = useState(CUSTOMERS[0].id);
  const [poNumber, setPoNumber] = useState('');
  const [plant, setPlant] = useState(PLANTS[0]);
  const [priority, setPriority] = useState<'Standard' | 'High' | 'Urgent'>('Standard');
  const [requestedDate, setRequestedDate] = useState('2026-12-28');
  const [packagingReq, setPackagingReq] = useState('Standard Export Carton');
  const [transportReq, setTransportReq] = useState('Dedicated FTL');
  const [instructions, setInstructions] = useState('');
  const [currency, setCurrency] = useState('USD');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [uploadedDocs, setUploadedDocs] = useState<Array<{ name: string; size: string; type: string; status: string }>>([
    { name: 'Customer_PO_Sample.pdf', size: '248 KB', type: 'Customer Purchase Order', status: 'Ready' },
  ]);

  const [lines, setLines] = useState<OrderLineItem[]>([
    {
      id: 'line-1',
      productCode: PRODUCTS[0].code,
      productName: PRODUCTS[0].name,
      configuration: PRODUCTS[0].configuration,
      quantity: 1000,
      unit: PRODUCTS[0].unit,
      unitPrice: PRODUCTS[0].unitPrice,
      totalValue: 1000 * PRODUCTS[0].unitPrice,
      requestedDate: '2026-12-28',
    },
  ]);

  const selectedCustomer = CUSTOMERS.find((c) => c.id === customerId) || CUSTOMERS[0];
  const totalOrderValue = lines.reduce((sum, l) => sum + l.totalValue, 0);
  const totalQuantity = lines.reduce((sum, l) => sum + l.quantity, 0);

  const updateLine = (idx: number, patch: Partial<OrderLineItem>) => {
    setLines((prev) =>
      prev.map((l, i) => {
        if (i !== idx) return l;
        const next = { ...l, ...patch };
        if (patch.productCode) {
          const prod = PRODUCTS.find((p) => p.code === patch.productCode);
          if (prod) {
            next.productName = prod.name;
            next.configuration = prod.configuration;
            next.unit = prod.unit;
            next.unitPrice = prod.unitPrice;
          }
        }
        next.totalValue = (Number(next.quantity) || 0) * (Number(next.unitPrice) || 0);
        return next;
      })
    );
  };

  const addLine = () => {
    const prod = PRODUCTS[lines.length % PRODUCTS.length];
    setLines((prev) => [
      ...prev,
      {
        id: `line-${Date.now()}`,
        productCode: prod.code,
        productName: prod.name,
        configuration: prod.configuration,
        quantity: 500,
        unit: prod.unit,
        unitPrice: prod.unitPrice,
        totalValue: 500 * prod.unitPrice,
        requestedDate,
      },
    ]);
  };

  const removeLine = (idx: number) => {
    if (lines.length <= 1) return;
    setLines((prev) => prev.filter((_, i) => i !== idx));
  };

  const handleFileUpload = (e: React.ChangeEvent<HTMLInputElement>, docType: string) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadedDocs((prev) => [
      ...prev,
      {
        name: file.name,
        size: `${Math.max(1, Math.round(file.size / 1024))} KB`,
        type: docType,
        status: 'Uploaded (Simulated)',
      },
    ]);
  };

  const validate = (): boolean => {
    const nextErrors: Record<string, string> = {};
    if (!poNumber.trim()) nextErrors.poNumber = 'Customer PO number is required.';
    else if (existingOrders.some((o) => o.poNumber.toLowerCase() === poNumber.trim().toLowerCase())) {
      nextErrors.poNumber = 'Duplicate Customer PO number already exists in Order Book.';
    }
    if (!requestedDate) nextErrors.requestedDate = 'Requested delivery date is required.';
    if (lines.length === 0 || lines.some((l) => l.quantity <= 0)) {
      nextErrors.lines = 'All order lines must have a quantity greater than zero.';
    }
    setErrors(nextErrors);
    return Object.keys(nextErrors).length === 0;
  };

  const buildOrder = (asDraft: boolean): CustomerOrder => {
    const nextNum = 1001 + existingOrders.length;
    const primaryLine = lines[0];
    return {
      id: `ORD-2026-${nextNum}`,
      poNumber: poNumber.trim() || `DRAFT-${nextNum}`,
      customerId: selectedCustomer.id,
      customerName: selectedCustomer.name,
      customerContact: selectedCustomer.contact,
      productCode: primaryLine.productCode,
      productName: primaryLine.productName,
      configuration: primaryLine.configuration,
      plant,
      orderQuantity: totalQuantity,
      confirmedQuantity: 0,
      unit: primaryLine.unit,
      unitPrice: primaryLine.unitPrice,
      totalValue: totalOrderValue,
      currency,
      paymentTerms: selectedCustomer.paymentTerms,
      requestedDeliveryDate: requestedDate,
      proposedDeliveryDate: '',
      committedDeliveryDate: '',
      estimatedDeliveryDate: '',
      createdDate: '2026-12-10',
      priority,
      status: asDraft ? 'Draft' : 'Validation Pending',
      riskLevel: 'Low',
      feasibilityResult: 'Assessment Pending',
      feasibilitySummary: asDraft ? 'Saved as draft.' : 'Submitted for order validation.',
      productionProgress: 0,
      lines,
      documents: uploadedDocs,
    };
  };

  const handleSubmit = () => {
    if (!validate()) return;
    onCreateOrder(buildOrder(false));
  };

  const handleSaveDraft = () => {
    onCreateOrder(buildOrder(true));
  };

  return (
    <div className="space-y-4 text-xs">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 font-medium"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Back to Order Book
          </button>
          <div>
            <h2 className="text-lg font-bold text-slate-900">New Customer Order</h2>
            <p className="text-xs text-slate-500">Capture and validate customer purchase order information.</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleSaveDraft}
            className="px-3.5 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50"
          >
            Save Draft
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-violet-600 text-white font-semibold hover:bg-violet-700"
          >
            <CheckCircle2 className="w-3.5 h-3.5" />
            Submit Order
          </button>
        </div>
      </div>

      {/* Section 1: Customer Information */}
      <Card className="p-4 space-y-3">
        <h3 className="text-sm font-bold text-slate-800">1. Customer Information</h3>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Customer Name *</label>
            <select
              value={customerId}
              onChange={(e) => setCustomerId(e.target.value)}
              className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white"
            >
              {CUSTOMERS.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Customer ID</label>
            <input readOnly value={selectedCustomer.id} className="w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-slate-600" />
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Customer PO Number *</label>
            <input
              type="text"
              value={poNumber}
              onChange={(e) => setPoNumber(e.target.value)}
              placeholder="e.g. PO-CUST-1099"
              className={`w-full h-8 px-2.5 rounded-lg border ${errors.poNumber ? 'border-rose-500' : 'border-slate-200'}`}
            />
            {errors.poNumber && (
              <p className="text-[11px] text-rose-600 flex items-center gap-1">
                <AlertCircle className="w-3 h-3" /> {errors.poNumber}
              </p>
            )}
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Contact Person</label>
            <input readOnly value={selectedCustomer.contact} className="w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-slate-600" />
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Email</label>
            <input readOnly value={selectedCustomer.email} className="w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-slate-600" />
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Phone</label>
            <input readOnly value={selectedCustomer.phone} className="w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-slate-600" />
          </div>
          <div className="md:col-span-2 space-y-1">
            <label className="text-[11px] font-medium text-slate-600">Ship-to Address</label>
            <input readOnly value={selectedCustomer.shipToAddress} className="w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-slate-600" />
          </div>
        </div>
      </Card>

      {/* Section 2: Product and Order Details */}
      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-slate-800">2. Product & Order Details</h3>
          <button
            type="button"
            onClick={addLine}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 font-medium"
          >
            <Plus className="w-3.5 h-3.5" /> Add Order Line
          </button>
        </div>

        {errors.lines && (
          <p className="text-[11px] text-rose-600 flex items-center gap-1">
            <AlertCircle className="w-3.5 h-3.5" /> {errors.lines}
          </p>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-2">Product</th>
                <th className="py-2 pr-2">Configuration</th>
                <th className="py-2 pr-2">Quantity</th>
                <th className="py-2 pr-2">Unit Price</th>
                <th className="py-2 pr-2">Total Value</th>
                <th className="py-2 pr-2">Requested Date</th>
                <th className="py-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {lines.map((line, idx) => (
                <tr key={line.id}>
                  <td className="py-2 pr-2">
                    <select
                      value={line.productCode}
                      onChange={(e) => updateLine(idx, { productCode: e.target.value })}
                      className="h-8 px-2 rounded border border-slate-200 bg-white"
                    >
                      {PRODUCTS.map((p) => (
                        <option key={p.code} value={p.code}>{p.code} - {p.name}</option>
                      ))}
                    </select>
                  </td>
                  <td className="py-2 pr-2 text-slate-600">{line.configuration}</td>
                  <td className="py-2 pr-2">
                    <input
                      type="number"
                      min={1}
                      value={line.quantity}
                      onChange={(e) => updateLine(idx, { quantity: Number(e.target.value) })}
                      className="w-24 h-8 px-2 rounded border border-slate-200"
                    />
                  </td>
                  <td className="py-2 pr-2">{currency} {line.unitPrice}</td>
                  <td className="py-2 pr-2 font-semibold">{currency} {line.totalValue.toLocaleString()}</td>
                  <td className="py-2 pr-2">
                    <input
                      type="date"
                      value={line.requestedDate}
                      onChange={(e) => updateLine(idx, { requestedDate: e.target.value })}
                      className="h-8 px-2 rounded border border-slate-200"
                    />
                  </td>
                  <td className="py-2">
                    {lines.length > 1 && (
                      <button
                        type="button"
                        onClick={() => removeLine(idx)}
                        className="p-1 text-rose-500 hover:bg-rose-50 rounded"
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

        <div className="flex justify-end gap-6 pt-2 border-t border-slate-100 text-xs">
          <div>Total Quantity: <span className="font-bold text-slate-900">{totalQuantity.toLocaleString()} EA</span></div>
          <div>Total Order Value: <span className="font-bold text-violet-700">{currency} {totalOrderValue.toLocaleString()}</span></div>
        </div>
      </Card>

      {/* Section 3 & 4: Delivery & Documents */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-4 space-y-3">
          <h3 className="text-sm font-bold text-slate-800">3. Delivery Requirements</h3>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Manufacturing Plant</label>
              <select value={plant} onChange={(e) => setPlant(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                {PLANTS.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Requested Delivery Date *</label>
              <input type="date" value={requestedDate} onChange={(e) => setRequestedDate(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200" />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Delivery Priority</label>
              <select value={priority} onChange={(e) => setPriority(e.target.value as 'Standard' | 'High' | 'Urgent')} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                <option value="Standard">Standard</option>
                <option value="High">High</option>
                <option value="Urgent">Urgent</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Currency</label>
              <select value={currency} onChange={(e) => setCurrency(e.target.value)} className="w-full h-8 px-2 rounded-lg border border-slate-200 bg-white">
                <option value="USD">USD</option>
                <option value="INR">INR</option>
                <option value="EUR">EUR</option>
              </select>
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Packaging Requirements</label>
              <input value={packagingReq} onChange={(e) => setPackagingReq(e.target.value)} className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Transportation Requirements</label>
              <input value={transportReq} onChange={(e) => setTransportReq(e.target.value)} className="w-full h-8 px-2.5 rounded-lg border border-slate-200" />
            </div>
            <div className="col-span-2 space-y-1">
              <label className="text-[11px] font-medium text-slate-600">Special Customer Instructions</label>
              <textarea
                rows={2}
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
                placeholder="Optional delivery dock or QA certificate instructions..."
                className="w-full p-2 rounded-lg border border-slate-200"
              />
            </div>
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-slate-800">4. Supporting Documents</h3>
            <label className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-violet-50 text-violet-700 font-semibold cursor-pointer hover:bg-violet-100">
              <Upload className="w-3.5 h-3.5" />
              Upload PO / Spec
              <input type="file" className="hidden" onChange={(e) => handleFileUpload(e, 'Customer Purchase Order')} />
            </label>
          </div>
          <div className="space-y-2">
            {uploadedDocs.map((doc, idx) => (
              <div key={`${doc.name}-${idx}`} className="flex items-center justify-between p-2.5 rounded-lg border border-slate-200 bg-slate-50">
                <div>
                  <div className="font-medium text-slate-800">{doc.name}</div>
                  <div className="text-[10px] text-slate-500">{doc.type} · {doc.size}</div>
                </div>
                <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-700 text-[10px] font-semibold">
                  {doc.status}
                </span>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
};
