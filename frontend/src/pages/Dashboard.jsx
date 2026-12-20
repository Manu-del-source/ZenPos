import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertTriangle, Banknote, BarChart3, Contact, Package, RefreshCw, ReceiptText, Users, Wallet } from 'lucide-react';
import api from '../services/api';

function Panel({ title, children, note }) {
  return <section className="min-w-0 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
    <h2 className="font-bold tracking-tight">{title}</h2>
    {note && <p className="mt-1 text-xs text-stone-600">{note}</p>}
    <div className="mt-3 divide-y divide-stone-100">{children}</div>
  </section>;
}

function Row({ name, detail, value, warn }) {
  return <div className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
    <div className="min-w-0 break-words font-semibold">{name}
      {detail && <div className="mt-1 text-xs font-normal text-stone-600">{detail}</div>}
    </div>
    <strong className={warn ? 'text-red-700' : 'text-stone-900'}>{value}</strong>
  </div>;
}

function Summary({ data, unit }) {
  const money = amount => amount == null ? 'Unavailable' : data.currency + ' ' +
    Number(amount).toLocaleString('en-KE', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const time = date => new Date(date).toLocaleTimeString('en-KE', { timeZone: data.timezone, hour: '2-digit', minute: '2-digit' });
  const max = Math.max(...data.trend.map(day => Number(day.amount)), 1);
  const drawers = data.drawers;
  const cards = [
    ['Today’s sales', money(data.revenue), Banknote, 'Settled sales before refunds', 'bg-emerald-50 text-emerald-700'],
    ['Transactions', data.count, ReceiptText, 'Fully paid sales', 'bg-blue-50 text-blue-700'],
    ['Gross profit', money(data.profit), BarChart3, data.profit == null ? 'Missing historical costs' : 'After refunds and cost of goods', 'bg-violet-50 text-violet-700'],
    drawers ? ['Open tills', drawers.open + ' / ' + drawers.active, Wallet, 'All permitted branches', 'bg-orange-50 text-orange-700']
      : ['Refunds', money(data.refunds), Wallet, 'Completed today', 'bg-orange-50 text-orange-700'],
  ];
  return <>
    <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {cards.map(([label, value, Icon, detail, color]) => <section key={label} className="min-w-0 rounded-2xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between gap-2 text-sm font-semibold text-stone-600">{label}
          <span className={'rounded-xl p-2 ' + color}><Icon size={18} /></span></div>
        <div className="my-2 break-words text-2xl font-black tracking-tight">{value}</div>
        <p className="text-xs text-stone-600">{detail}</p>
      </section>)}
    </div>
    <div className="mt-4 grid gap-4 lg:grid-cols-2">
      <Panel title="Sales over seven days" note="Settled sales by business date">
        <div className="flex items-end gap-1 pt-4">
          {data.trend.map(({ day, amount }) => <div key={day} className="min-w-0 flex-1 text-center" title={day + ' · ' + money(amount)} aria-label={day + ' · ' + money(amount)}>
            <div className="text-[10px] font-semibold">{Intl.NumberFormat('en', { notation: 'compact' }).format(amount)}</div>
            <div className="mx-auto my-2 flex h-32 w-2/3 items-end rounded-md bg-stone-50">
              <div className={'w-full rounded-md ' + (day === data.date ? 'bg-[#ff5938]' : 'bg-[#374c46]')}
                style={{ height: (100 * Number(amount) / max) + '%' }} />
            </div>
            <span className="text-xs text-stone-600">{new Date(day + 'T12:00:00Z').toLocaleDateString('en', { weekday: 'short', timeZone: 'UTC' })}</span>
          </div>)}
        </div>
      </Panel>
      <Panel title="Payment overview" note="Completed payments on today’s settled sales">
        <Row name="Cash recorded" value={money(data.payments.CASH || 0)} detail="Includes card payments entered as cash" />
        <Row name="M-Pesa" value={money(data.payments.MPESA || 0)} />
        <Row name="Refunds completed today" value={money(data.refunds)} />
        <Row name="Manual M-Pesa awaiting review" value={data.unreviewed} warn={data.unreviewed > 0} />
      </Panel>
      <Panel title="Recent transactions" note="Latest paid sales today">
        {data.recent.map(row => <Row key={row.sale_number} name={row.sale_number} value={money(row.total_amount)}
          detail={[time(row.created_at), row.business_unit__name, row.payment_method].filter(Boolean).join(' · ')} />)}
        {!data.recent.length && <Row name="No settled sales today" />}
      </Panel>
      <Panel title="Low stock" note={data.low_count + ' items at or below threshold across permitted branches'}>
        {data.stock.map((row, i) => <Row key={i} name={row.name} detail={'Threshold ' + Number(row.low_stock_threshold)}
          value={Number(row.report_stock) <= 0 ? 'Out of stock' : Number(row.report_stock) + ' left'} warn />)}
        {!data.low_count && <Row name="No low-stock alerts" />}
      </Panel>
      <Panel title="Department performance" note={unit ? 'Selected department' : 'All permitted departments'}>
        {data.departments.map((row, i) => <Row key={i} name={row.business_unit__name || 'Unassigned'}
          detail={[row.branch__name, row.count + ' sales'].filter(Boolean).join(' · ')} value={money(row.amount)} />)}
        {!data.departments.length && <Row name="No settled sales today" />}
      </Panel>
      <Panel title="Review today" note="Shift declarations and purchase orders cover all permitted branches">
        <Row name="Sales voided" value={data.voids} warn={data.voids > 0} />
        {data.pending != null && <Row name="Orders awaiting approval" value={data.pending} />}
        {drawers && <>
          <Row name="Card declarations" detail="Shifts closed today · already included in cash entries" value={money(drawers.cards)} />
          <Row name="Cash shortages" detail="Closed shifts only" value={money(drawers.shortages)} warn={drawers.shortages > 0} />
        </>}
      </Panel>
      <Panel title="Best sellers by sales value">
        {data.products.map(row => <Row key={row.product_id} name={row.product__name} value={money(row.amount)} />)}
        {!data.products.length && <Row name="No products sold today" />}
      </Panel>
      <Panel title="Cashier performance" note="Top five by settled sales">
        {data.cashiers.map(row => <Row key={row.cashier__username} name={row.cashier__username} detail={row.count + ' sales'} value={money(row.amount)} />)}
        {!data.cashiers.length && <Row name="No settled sales today" />}
      </Panel>
    </div>
  </>;
}

function ManagerDashboard({ user }) {
  const [unit, setUnit] = useState('');
  const [version, setVersion] = useState(0);
  const [data, setData] = useState(null);
  const [units, setUnits] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(true);
  useEffect(() => {
    let active = true;
    let timer;
    const controller = new AbortController();
    async function load() {
      setBusy(true);
      try {
        const result = await api.get('/analytics/dashboard/', {
          params: unit ? { business_unit: unit } : {}, signal: controller.signal, timeout: 20000,
        });
        if (!active) return;
        setUnits(result.data.units);
        setData(result.data);
        setError('');
      } catch (err) {
        if (!active) return;
        setData(null);
        setError(err.response?.data?.detail || 'Unable to refresh this dashboard. Check your connection and retry.');
      } finally {
        if (active) {
          setBusy(false);
          timer = setTimeout(load, 60000);
        }
      }
    }
    load();
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [unit, version]);
  return <div className="mx-auto max-w-[1500px] p-4 tabular-nums sm:p-7">
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="page-title">{user.roles?.includes('ACCOUNTANT') ? 'Financial overview' : 'Business overview'}</h1>
        <p className="mt-1 text-xs text-stone-600" aria-live="polite">{data ?
          'Updated ' + new Date(data.as_of).toLocaleString('en-KE', { timeZone: data.timezone }) + ' · ' + data.timezone + ' · Refreshes every minute'
          : busy ? 'Loading overview…' : 'Data unavailable'}</p>
      </div>
      <div className="flex min-w-0 max-w-full flex-wrap gap-2">
        <select className="input min-w-0 max-w-full sm:!w-auto" aria-label="Sales department" value={unit}
          onChange={event => { setData(null); setUnit(event.target.value); }}>
          <option value="">All departments</option>
          {units.map(item => <option key={item.id} value={item.id}>{item.branch__name} · {item.name}</option>)}
        </select>
        <button className="btn-secondary" disabled={busy} onClick={() => setVersion(v => v + 1)}>
          <RefreshCw size={16} className={busy ? 'animate-spin' : ''} /> Refresh
        </button>
      </div>
    </div>
    {error && <p role="alert" className="rounded-xl bg-red-50 p-4 text-red-800">{error}</p>}
    {data && <Summary data={data} unit={unit} />}
  </div>;
}

const HRWorkspace = () => {
  const [counts, setCounts] = useState({});

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    Promise.all([
      api.get('/employees/', { params: { page_size: 1 } }),
      api.get('/employees/', { params: { status: 'ACTIVE', page_size: 1 } }),
      api.get('/branches/', { params: { page_size: 100 } }),
    ]).then(([all, activeStaff, sites]) => {
      if (!active) return;
      const count = ({ data }) => data.count ?? (data.results || data).length;
      setCounts({ total: count(all), active: count(activeStaff), branches: count(sites) });
    }).catch((err) => {
      if (active) setError(err.response?.data?.detail || 'Unable to load staff information. Check the account permissions.');
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const cards = [
    { label: 'Total employee records', value: counts.total, icon: Users },
    { label: 'Active employees', value: counts.active, icon: Contact },
    { label: 'Inactive / other status', value: counts.total - counts.active, icon: AlertTriangle },
    { label: 'Branches', value: counts.branches, icon: Package },
  ];

  return (
    <div className="zen-dashboard-page page-shell">
      <div className="mb-7 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="mb-2 text-xs font-bold uppercase tracking-[0.18em] text-[#FF5938]">People operations</p>
          <h1 className="page-title">HR workspace</h1>
          <p className="page-subtitle">Employee records and staff administration for your organization.</p>
        </div>
        <Link to="/staff" className="btn-primary"><Users size={16} /> Manage employees</Link>
      </div>

      {error && <div role="alert" className="mb-5 rounded-xl border border-amber-500/30 bg-amber-500/10 p-4 text-sm text-amber-700">{error}</div>}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {cards.map(({ label, value, icon: Icon }) => (
          <div key={label} className="panel p-5">
            <div className="mb-5 flex items-center justify-between">
              <span className="text-xs font-semibold text-[#756F66]">{label}</span>
              <Icon size={18} className="text-[#FF5938]" />
            </div>
            <div className="text-2xl font-black tracking-tight text-[#171715]">{loading || error ? '—' : value}</div>
          </div>
        ))}
      </div>

      <section className="mt-5 panel">
        <div className="panel-header">
          <div><h2 className="font-bold text-[#171715]">Staff administration</h2><p className="mt-1 text-xs text-[#756F66]">Current employee-record tools available in ZenPOS.</p></div>
        </div>
        <div className="grid gap-3 p-4 sm:grid-cols-2">
          <Link to="/staff" className="rounded-xl border border-slate-800 bg-slate-950 p-4 transition hover:border-[#FF5938]/40 hover:bg-slate-900">
            <Users size={20} className="mb-3 text-[#FF5938]" /><div className="text-sm font-bold text-[#171715]">Employee directory</div><div className="mt-1 text-xs text-[#756F66]">Create, search, update and maintain employee records.</div>
          </Link>
          <Link to="/staff" className="rounded-xl border border-slate-800 bg-slate-950 p-4 transition hover:border-[#FF5938]/40 hover:bg-slate-900">
            <Contact size={20} className="mb-3 text-[#FF5938]" /><div className="text-sm font-bold text-[#171715]">Employment status</div><div className="mt-1 text-xs text-[#756F66]">Review active, inactive, suspended and terminated records.</div>
          </Link>
        </div>
      </section>

    </div>
  );
};

export default function Dashboard({ user }) {
  if (user.permissions?.includes('users.manage') &&
      (user.roles?.includes('HR_MANAGER') || !user.permissions.includes('reports.view'))) {
    return <HRWorkspace />;
  }
  return <ManagerDashboard user={user} />;
}
