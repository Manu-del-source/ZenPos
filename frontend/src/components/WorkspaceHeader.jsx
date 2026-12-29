import React, { useEffect, useRef, useState } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { ChevronDown, LogOut, Menu, Receipt, ShoppingCart, ShieldCheck, X } from 'lucide-react';
import './WorkspaceHeader.css';

// Only routes already approved by AppLayout can be displayed here.
// Keep the menu order independent of the default landing page for each role.
const groups = [
  ['Sales', ['/orders', '/shift', '/etims']],
  ['Restaurant', ['/restaurant-orders', '/kitchen', '/restaurant-setup']],
  ['Inventory', ['/inventory', '/stock-ledger', '/stock-counts', '/transfers']],
  ['Purchasing', ['/suppliers', '/purchase-orders', '/goods-receiving']],
  ['Customers', ['/customers', '/loyalty']],
  ['Reports', ['/dashboard', '/reports']],
  ['Admin', ['/staff', '/access', '/settings', '/super-admin']],
];

function pageLabel(item, roles) {
  if (item.to === '/dashboard') {
    if (roles.includes('HR_MANAGER')) return 'HR workspace';
    if (roles.includes('MANAGER')) return 'Manager workspace';
  }
  return item.label;
}

export default function WorkspaceHeader({ user, home, items, onLogout, registerRef, receiptAction }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(null);
  const [mobile, setMobile] = useState(false);
  const header = useRef(null);
  const menuButton = useRef(null);
  const trigger = useRef(null);
  const username = user.username || 'User';
  const roles = user.roles || [];
  const organization = user.organization_name || user.organization?.name || 'ZenPOS store';
  const byPath = new Map(items.map((item) => [item.to, item]));
  const sections = groups.map(([name, paths]) => ({
    name,
    links: paths.map((path) => byPath.get(path)).filter(Boolean),
  })).filter(({ links }) => links.length);
  const current = byPath.get(pathname);
  const close = () => {
    setOpen(null);
    setMobile(false);
  };

  useEffect(() => {
    if (!open && !mobile) return;
    const dismiss = (event) => {
      if (!header.current?.contains(event.target)) close();
    };
    const escape = (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (open) {
        setOpen(null);
        trigger.current?.focus();
      } else {
        setMobile(false);
        menuButton.current?.focus();
      }
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    document.addEventListener('keydown', escape, true);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
      document.removeEventListener('keydown', escape, true);
    };
  }, [open, mobile]);

  const toggle = (name, event) => {
    trigger.current = event.currentTarget;
    if (name === 'Account') setMobile(false);
    setOpen(open === name ? null : name);
  };

  return (
    <header className="workspace-header" ref={header}>
      {sections.length > 0 && (
        <button type="button" className="workspace-toggle" ref={menuButton}
          aria-label={mobile ? 'Close menu' : 'Open menu'} aria-controls="workspace-nav"
          aria-expanded={mobile} onClick={() => { setMobile(!mobile); setOpen(null); }}>
          {mobile ? <X size={21} /> : <Menu size={21} />}
        </button>
      )}
      <Link className="workspace-brand" to={home} onClick={close} aria-label="ZenPOS home">
        <span aria-hidden="true">Z</span>
        <strong>Zen<span>POS</span></strong>
      </Link>
      {registerRef && <div className="workspace-register" ref={registerRef} onClick={close} />}
      <nav id="workspace-nav" aria-label="Workspace" className={mobile ? 'is-open' : ''}>
        {sections.map(({ name, links }) => {
          if (links.length === 1) {
            const item = links[0];
            return (
              <NavLink key={name} className="workspace-tab" to={item.to} onClick={close}>
                {pageLabel(item, roles)}
              </NavLink>
            );
          }
          const expanded = open === name;
          return (
            <div className="workspace-group" key={name}>
              <button type="button" className="workspace-tab" data-current={links.includes(current)}
                aria-controls={expanded ? 'workspace-' + name : undefined}
                aria-expanded={expanded} onClick={(event) => toggle(name, event)}>
                {name} <ChevronDown size={14} aria-hidden="true" />
              </button>
              {expanded && (
                <div className="workspace-panel" id={'workspace-' + name}>
                  {links.map((item) => (
                    <NavLink key={item.to} to={item.to} onClick={close}>
                      <item.icon size={17} aria-hidden="true" />
                      {item.to === '/orders' ? 'Sales history' : pageLabel(item, roles)}
                    </NavLink>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </nav>
      {current && <span className="workspace-current">{pageLabel(current, roles)}</span>}
      {home === '/restaurant-orders' && byPath.has(home) && !byPath.has('/pos') && (
        <NavLink to={home} className="workspace-sale" onClick={close}>Restaurant orders</NavLink>
      )}
      {byPath.has('/pos') && (
        <NavLink to="/pos" className="workspace-sale" onClick={close}>
          <ShoppingCart size={17} aria-hidden="true" /> New sale
        </NavLink>
      )}
      <div className="workspace-account">
        <button type="button" aria-label={'Account for ' + username} aria-expanded={open === 'Account'}
          onClick={(event) => toggle('Account', event)}>
          <span className="workspace-avatar">{username.slice(0, 1).toUpperCase()}</span>
          <span className="workspace-identity">
            <strong>{username}</strong>
            <span>{organization}</span>
          </span>
          <ChevronDown size={14} aria-hidden="true" />
        </button>
        {open === 'Account' && (
          <div className="workspace-panel">
            <div className="workspace-profile">
              <strong>{username}</strong>
              <span>{organization}</span>
              {roles.length > 0 && <span>{roles.join(', ').replaceAll('_', ' ')}</span>}
            </div>
            {receiptAction && (
              <button type="button" onClick={() => { close(); receiptAction.open(); }}>
                <Receipt size={17} aria-hidden="true" /> Recent receipts
              </button>
            )}
            <NavLink to="/privacy" onClick={close}><ShieldCheck size={17} /> Privacy notice</NavLink>
            <button type="button" onClick={onLogout}><LogOut size={17} /> Sign out</button>
          </div>
        )}
      </div>
    </header>
  );
}
