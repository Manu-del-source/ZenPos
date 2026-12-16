import React, { useEffect } from 'react';
import { Link } from 'react-router-dom';
import Brand from '../components/site/Brand';
import SiteFooter from '../components/site/SiteFooter';
import '../styles/site.css';

const operator = (import.meta.env.VITE_PRIVACY_OPERATOR_NAME || '').trim();
const contact = (import.meta.env.VITE_PRIVACY_CONTACT_EMAIL || '').trim();
const hasContact = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contact);

export default function Privacy() {
  useEffect(() => {
    if (typeof document === 'undefined') return;
    const previousTitle = document.title;
    document.title = 'Privacy notice | ZenPOS';
    return () => { document.title = previousTitle; };
  }, []);

  return (
    <div className="zenpos-site">
      <div className="privacy-header">
        <Brand />
        <Link to="/">Back to home</Link>
      </div>
      <article className="privacy-document" aria-labelledby="privacy-title">
        <h1 id="privacy-title">Privacy notice</h1>
        <p className="privacy-lead">How personal information is handled in the ZenPOS retail and restaurant workspace.</p>
        <section>
          <h2>Who handles your information</h2>
          <p>ZenPOS is point-of-sale and business operations software. The business using ZenPOS normally decides why it collects its employees’, customers’ and suppliers’ information and is responsible for its own privacy notice, lawful grounds and retention decisions.</p>
          <p>{operator || 'The ZenPOS software operator'} may process information on the business’s documented instructions when providing hosting, maintenance or support. For its own website, business contacts and service administration, the operator may act as a controller. Roles depend on the deployment and service agreement. A self-hosted installation may keep business data under the customer’s control; it does not necessarily prevent the operator or other authorized support providers from accessing data.</p>
        </section>
        <section>
          <h2>Information and purposes</h2>
          <ul>
            <li>Staff accounts, names, usernames, roles, authentication and activity records: to give authorized staff appropriate access, manage sessions and investigate account security.</li>
            <li>Customer names and phone numbers entered into the customer directory, loyalty records and purchase history: to support customer lookup, loyalty and the business’s sales and service operations.</li>
            <li>Sales, returns, receipts, payments, shifts, stock and supplier records: to operate the till, reconcile transactions, maintain records and support the business’s reporting and applicable obligations.</li>
            <li>Restaurant orders and related operational details where enabled: to manage order fulfilment and kitchen operations.</li>
            <li>Technical and audit information, including access events and IP addresses in audit logs where captured: to secure the service, diagnose issues and account for changes.</li>
          </ul>
          <p>The business using ZenPOS must determine the appropriate basis for its own processing. Where the operator is a controller, it uses business contact and service information to provide the agreed service, meet applicable legal duties and protect the service where justified; consent must be obtained where required.</p>
        </section>
        <section>
          <h2>Payments</h2>
          <p>Where M-Pesa STK requests are enabled on the current Django API, a phone number is used to initiate the payment through the payment provider. New payment attempt and callback summaries are designed to retain reconciliation details rather than the spoken phone number or complete provider payload. Separately, a customer phone number deliberately entered into the customer directory is stored. Historical records, infrastructure logs and provider records require separate retention review. Never enter an M-Pesa PIN into ZenPOS.</p>
        </section>
        <section>
          <h2>Recipients and hosting</h2>
          <p>Authorized business users access records according to their permissions. Depending on the installation, hosting and database providers, payment providers such as Safaricom, email and authentication providers, and tax reporting services may receive information necessary to provide their functions. Google sign-in may be available if configured. A business-hosted installation may use different infrastructure than the hosted demo or service.</p>
          <p>Actual providers, their roles, data locations, remote support access and any international processing must be identified in the deployment and service documentation. Where transfers outside Kenya take place, the parties must establish the applicable transfer basis and safeguards. Contact the business or operator for details relevant to your installation.</p>
        </section>
        <section id="browser-storage">
          <h2>Browser storage and security</h2>
          <p>ZenPOS uses browser storage for authentication tokens, staff account state, checkout drafts and offline sales synchronization. Use a trusted till or device, protect accounts, and sign out when leaving the till. Offline queues may contain unsynchronized sales; do not clear storage without reconciling them first. Hosting and optional integrations may have separate storage or tracking practices; these must be disclosed and consent obtained when legally required.</p>
        </section>
        <section>
          <h2>Retention and privacy rights</h2>
          <p>Records should be retained only for necessary lawful purposes, including accounting, transaction and dispute records where applicable. The current customer archive feature hides a customer from the active directory but does not itself erase personal data. The responsible business must review lawful erasure or anonymization requests, audit records, backups and third-party copies.</p>
          <p>Subject to applicable law, you can request information about processing, access, correction, erasure, restriction, portability, object to certain processing or withdraw consent where applicable. Contact the business that collected the information first for customer, employee or supplier records. It can involve ZenPOS in responding if needed. Do not send passwords, payment PINs or one-time verification codes.</p>
        </section>
        <section>
          <h2>Contact and complaints</h2>
          {hasContact ? (
            <p>For privacy concerns involving the ZenPOS operator, email <a href={'mailto:' + contact}>{contact}</a>.</p>
          ) : (
            <p>For privacy concerns involving the ZenPOS operator, use the privacy or support contact named in your service agreement. A public privacy email has not been configured for this installation.</p>
          )}
          <p>You may also contact Kenya’s <a href="https://www.odpc.go.ke/contact-us/">Office of the Data Protection Commissioner</a> if you have concerns about the handling of your personal information.</p>
        </section>
      </article>
      <SiteFooter />
    </div>
  );
}
