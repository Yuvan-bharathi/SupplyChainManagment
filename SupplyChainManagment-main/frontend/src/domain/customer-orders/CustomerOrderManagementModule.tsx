import React, { useState } from 'react';
import {
  BookOpen,
  FilePlus2,
  Cpu,
  CalendarCheck,
  Route,
  ShoppingCart,
} from 'lucide-react';
import {
  CustomerOrder,
  INITIAL_ORDERS,
} from './customerOrderStore';
import { CustomerOrderTab, OrderBookSubpage } from './OrderBookSubpage';
import { NewOrderIntakeSubpage } from './NewOrderIntakeSubpage';
import { OrderFeasibilitySubpage } from './OrderFeasibilitySubpage';
import { DeliveryCommitmentSubpage } from './DeliveryCommitmentSubpage';
import { OrderTrackingSubpage } from './OrderTrackingSubpage';

interface CustomerOrderManagementModuleProps {
  initialTab?: CustomerOrderTab;
}

export const CustomerOrderManagementModule: React.FC<CustomerOrderManagementModuleProps> = ({
  initialTab = 'order-book',
}) => {
  const [orders, setOrders] = useState<CustomerOrder[]>(INITIAL_ORDERS);
  const [activeTab, setActiveTab] = useState<CustomerOrderTab>(initialTab);
  const [selectedOrderId, setSelectedOrderId] = useState<string>(INITIAL_ORDERS[1].id);

  const handleSelectTab = (tab: CustomerOrderTab, orderId?: string) => {
    if (orderId) setSelectedOrderId(orderId);
    setActiveTab(tab);
  };

  const handleUpdateOrder = (orderId: string, patch: Partial<CustomerOrder>) => {
    setOrders((prev) =>
      prev.map((o) => (o.id === orderId ? { ...o, ...patch } : o))
    );
  };

  const handleCreateOrder = (newOrder: CustomerOrder) => {
    setOrders((prev) => [newOrder, ...prev]);
    setSelectedOrderId(newOrder.id);
    setActiveTab('order-book');
  };

  const navItems: Array<{ id: CustomerOrderTab; label: string; icon: React.ReactNode }> = [
    { id: 'order-book', label: 'Order Book', icon: <BookOpen className="w-3.5 h-3.5" /> },
    { id: 'new-order', label: 'New Order Intake', icon: <FilePlus2 className="w-3.5 h-3.5" /> },
    { id: 'feasibility', label: 'Order Feasibility', icon: <Cpu className="w-3.5 h-3.5" /> },
    { id: 'commitment', label: 'Delivery Commitment', icon: <CalendarCheck className="w-3.5 h-3.5" /> },
    { id: 'tracking', label: 'Order Tracking', icon: <Route className="w-3.5 h-3.5" /> },
  ];

  return (
    <div className="space-y-4">
      {/* Module Header & Sub-Navigation */}
      <div className="bg-white rounded-xl border border-slate-200 p-3 shadow-sm flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-violet-100 text-violet-700 flex items-center justify-center">
            <ShoppingCart className="w-4 h-4" />
          </div>
          <div>
            <h1 className="text-base font-bold text-slate-900">Customer Order Management</h1>
            <p className="text-[11px] text-slate-500">End-to-end PO intake, feasibility, commitment &amp; delivery tracking</p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {navItems.map((item) => {
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                  active
                    ? 'bg-violet-600 text-white shadow-sm'
                    : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Active Subpage */}
      {activeTab === 'order-book' && (
        <OrderBookSubpage
          orders={orders}
          onSelectTab={handleSelectTab}
          onUpdateOrder={handleUpdateOrder}
          onRefresh={() => setOrders((prev) => [...prev])}
        />
      )}
      {activeTab === 'new-order' && (
        <NewOrderIntakeSubpage
          existingOrders={orders}
          onBack={() => setActiveTab('order-book')}
          onCreateOrder={handleCreateOrder}
        />
      )}
      {activeTab === 'feasibility' && (
        <OrderFeasibilitySubpage
          orders={orders}
          selectedOrderId={selectedOrderId}
          onSelectOrderId={setSelectedOrderId}
          onUpdateOrder={handleUpdateOrder}
          onNavigateTab={handleSelectTab}
        />
      )}
      {activeTab === 'commitment' && (
        <DeliveryCommitmentSubpage
          orders={orders}
          selectedOrderId={selectedOrderId}
          onSelectOrderId={setSelectedOrderId}
          onUpdateOrder={handleUpdateOrder}
          onNavigateTab={handleSelectTab}
        />
      )}
      {activeTab === 'tracking' && (
        <OrderTrackingSubpage
          orders={orders}
          selectedOrderId={selectedOrderId}
          onSelectOrderId={setSelectedOrderId}
          onUpdateOrder={handleUpdateOrder}
        />
      )}
    </div>
  );
};
