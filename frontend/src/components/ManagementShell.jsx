import React, { useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { LogOut, Menu, PanelLeft, X } from 'lucide-react';

export default function ManagementShell({ user, items, onLogout, children }) {
  const [compact, setCompact] = useState(false);
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  const sorted = [...items].sort((a, b) => Number(b.to === '/dashboard') - Number(a.to === '/dashboard'));
  const name = [user.first_name, user.last_name].filter(Boolean).join(' ') || user.username;
  return (
    <div className="flex min-h-screen" onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }}>
      {open && <button type="button" aria-label="Close navigation" className="fixed inset-0 z-30 bg-black/30 lg:hidden" onClick={() => setOpen(false)} />}
      <aside className={`fixed inset-y-0 left-0 z-40 flex-col border-r border-stone-200 bg-white lg:sticky lg:top-0 lg:flex lg:h-screen lg:shrink-0 ${open ? 'flex' : 'hidden'} ${compact ? 'lg:w-20' : 'lg:w-56'} w-64`}>
        <div className="flex h-16 shrink-0 items-center justify-between border-b border-stone-100 px-5">
          <div className="flex items-center gap-2 font-black"><span className="grid size-9 place-items-center rounded-xl bg-[#ff5938]">Z</span>
            <span className={compact ? 'lg:hidden' : ''}>Zen<span className="text-[#d63919]">POS</span></span></div>
          <button type="button" aria-label="Dismiss menu" className="lg:hidden" onClick={() => setOpen(false)}><X size={20} /></button>
        </div>
        <nav aria-label="Management" className="flex-1 space-y-1 overflow-y-auto p-3">
          {sorted.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} title={label} aria-label={label}
            onClick={() => setOpen(false)}
            className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-semibold ${pathname === to ? 'bg-[#ffe9e2] text-[#a42c12]' : 'text-stone-600 hover:bg-stone-100'} ${compact ? 'lg:justify-center' : ''}`}>
            <Icon size={17} /><span className={compact ? 'lg:hidden' : ''}>{label}</span>
          </NavLink>)}
        </nav>
        <button type="button" aria-label="Sign out" onClick={onLogout} className="flex items-center gap-3 border-t border-stone-100 p-5 text-sm font-bold">
          <LogOut size={18} /><span className={compact ? 'lg:hidden' : ''}>Sign out</span>
        </button>
      </aside>
      <div className="min-w-0 flex-1">
        <header className="flex h-16 items-center gap-3 border-b border-stone-200 bg-white px-4 sm:px-7">
          <button className="lg:hidden" aria-label="Open navigation" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={20} /></button>
          <button className="hidden lg:block" aria-label="Toggle sidebar" aria-expanded={!compact} onClick={() => setCompact(!compact)}><PanelLeft size={19} /></button>
          <span className="text-sm font-bold">Management</span>
          <div className="ml-auto min-w-0 text-right"><p className="truncate text-sm font-bold">{name}</p>
            <p className="truncate text-xs text-stone-500">{user.roles?.join(' · ').replaceAll('_', ' ')}</p></div>
          <span className="grid size-9 shrink-0 place-items-center rounded-full bg-orange-100 font-bold text-orange-900">{name?.[0]?.toUpperCase()}</span>
        </header>
        {children}
      </div>
    </div>
  );
}
