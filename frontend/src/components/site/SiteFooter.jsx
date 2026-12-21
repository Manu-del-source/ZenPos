import React from 'react';
import { Link } from 'react-router-dom';
import Brand from './Brand';

function SiteFooter() {
  return (
    <footer className="site-footer">
      <div className="footer-main">
        <div className="footer-brand-column">
          <Brand tone="dark" />
          <p>Retail operations, in one place.</p>
        </div>
        <div className="footer-link-column">
          <b>ZenPOS</b>
          <Link to="/privacy">Privacy notice</Link>
          <Link to="/login">Sign in</Link>
        </div>
      </div>
      <div className="footer-bottom">
        <span>© {new Date().getFullYear()} ZenPOS</span>
        <span>Retail operations, in one place.</span>
      </div>
    </footer>
  );
}

export default SiteFooter;
