import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Lock, Mail, ShieldCheck } from 'lucide-react';
import api, { apiError } from '../services/api';
import Brand from '../components/site/Brand';
import '../styles/site.css';
import '../styles/login.css';

export default function PasswordReset() {
  const [params] = useSearchParams();
  const uid = params.get('uid');
  const token = params.get('token');
  const isSetup = Boolean(uid && token);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    setError('');
    if (isSetup && password !== confirm) {
      setError('The passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      if (isSetup) {
        await api.post('/auth/password-reset/confirm/', { uid, token, password });
      } else {
        await api.post('/auth/password-reset/', { email });
      }
      setDone(true);
    } catch (err) {
      setError(apiError(err, 'Could not complete the request.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <aside className="login-brand-panel" aria-label="ZenPOS">
        <div className="login-brand-top"><Brand tone="dark" /></div>
        <div className="login-brand-body">
          <span className="eyebrow eyebrow--light">SECURE ACCOUNT ACCESS</span>
          <h1>Your account.<br /><em>Your control.</em></h1>
          <p>Use a secure email link to set or recover your ZenPOS password.</p>
        </div>
        <div className="login-brand-foot"><span>© {new Date().getFullYear()} ZenPOS</span><Link to="/login"><ArrowLeft size={14} /> Back to sign in</Link></div>
      </aside>
      <main className="login-form-panel">
        <div className="login-form-wrap">
          <div className="login-form-card">
            <div className="login-mobile-brand"><Brand /></div>
            <h2>{isSetup ? 'Choose a password' : 'Reset your password'}</h2>
            <p>{isSetup ? 'Create a private password for your ZenPOS account.' : 'Enter your account email. If it matches an active account, we will send a reset link.'}</p>
            {error && <div className="login-error" role="alert"><ShieldCheck size={17} /> {error}</div>}
            {done ? (
              <div className="login-hint" role="status">
                <ShieldCheck size={17} />
                {isSetup ? 'Your password has been updated. You can now sign in.' : 'If an active account uses that email, a password link has been sent.'}
              </div>
            ) : (
              <form onSubmit={submit} className="login-form">
                {!isSetup ? (
                  <div className="login-field">
                    <label htmlFor="reset-email">Email address</label>
                    <div className="login-input-wrap"><Mail size={17} /><input id="reset-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" /></div>
                  </div>
                ) : (
                  <>
                    <div className="login-field">
                      <label htmlFor="new-password">New password</label>
                      <div className="login-input-wrap"><Lock size={17} /><input id="new-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={10} autoComplete="new-password" /></div>
                    </div>
                    <div className="login-field">
                      <label htmlFor="confirm-password">Confirm password</label>
                      <div className="login-input-wrap"><Lock size={17} /><input id="confirm-password" type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required minLength={10} autoComplete="new-password" /></div>
                    </div>
                  </>
                )}
                <button type="submit" className="login-submit" disabled={busy}>{busy ? 'Please wait…' : isSetup ? 'Save password' : 'Send reset link'}</button>
              </form>
            )}
            <Link className="login-back-link" to="/login"><ArrowLeft size={14} /> Back to sign in</Link>
          </div>
        </div>
      </main>
    </div>
  );
}
