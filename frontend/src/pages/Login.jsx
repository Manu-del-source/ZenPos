import React, { useEffect, useState } from 'react';
import api, { apiError, clearSession } from '../services/api';
import { loginAndLoadProfile } from '../services/loginSession';
import { loginDestination } from '../lib/restaurantAccess';
import { Link, useNavigate } from 'react-router-dom';
import { Eye, EyeOff, Lock, User } from 'lucide-react';
import Brand from '../components/site/Brand';
import '../styles/site.css';
import '../styles/staffSignIn.css';

const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID;

const Login = () => {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [visible, setVisible] = useState(false);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    const renderGoogleButton = () => {
      const container = document.getElementById('google-signin-button');
      if (!GOOGLE_CLIENT_ID || !container || !window.google?.accounts?.id) return;
      container.innerHTML = '';
      window.google.accounts.id.initialize({
        client_id: GOOGLE_CLIENT_ID,
        callback: async ({ credential }) => {
          setError('');
          setSubmitting(true);
          try {
            const { data } = await api.post('/auth/google/', { credential });
            localStorage.setItem('token', data.access);
            localStorage.setItem('refreshToken', data.refresh);
            localStorage.setItem('user', JSON.stringify(data.user));
            window.dispatchEvent(new Event('zenpos:auth'));
            navigate(loginDestination(data.user));
          } catch (err) {
            setError(apiError(err, 'Google sign-in failed.'));
          } finally {
            setSubmitting(false);
          }
        },
      });
      window.google.accounts.id.renderButton(container, {
        theme: 'outline', size: 'large', shape: 'rectangular',
        text: 'continue_with', width: Math.min(320, container.clientWidth || 320),
      });
    };
    window.addEventListener('google-gis-loaded', renderGoogleButton);
    renderGoogleButton();
    return () => window.removeEventListener('google-gis-loaded', renderGoogleButton);
  }, [navigate]);

  const handleLogin = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setVisible(false);
    setError('');
    setSubmitting(true);

    try {
      const profile = await loginAndLoadProfile({
        api,
        username,
        password,
        storage: window.localStorage,
        clearSession,
      });

      window.dispatchEvent(new Event('zenpos:auth'));
      navigate(loginDestination(profile));
    } catch (err) {
      setError(apiError(err, err?.message || 'Authentication failed'));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="staff-signin">
      <section aria-labelledby="signin-title">
        <Brand />
        <h1 id="signin-title">Staff sign in</h1>
        {error && <div role="alert">{error}</div>}
        <form onSubmit={handleLogin}>
          <div>
            <label htmlFor="login-username">Username</label>
            <div className="staff-control">
              <User size={18} aria-hidden="true" />
              <input id="login-username" name="username" type="text" placeholder="Enter your username"
                value={username} onChange={e => setUsername(e.target.value)} required
                autoComplete="username" autoCapitalize="none" spellCheck={false} />
            </div>
          </div>
          <div>
            <label htmlFor="login-password">Password</label>
            <div className="staff-control">
              <Lock size={18} aria-hidden="true" />
              <input id="login-password" name="password" type={visible ? 'text' : 'password'}
                placeholder="Enter your password" value={password} onChange={e => setPassword(e.target.value)}
                required autoComplete="current-password" />
              <button type="button" aria-label={visible ? 'Hide password' : 'Show password'}
                onClick={() => setVisible(value => !value)} disabled={submitting}>
                {visible ? <EyeOff size={19} /> : <Eye size={19} />}
              </button>
            </div>
          </div>
          <button type="submit" disabled={submitting}>
            {submitting ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
        {GOOGLE_CLIENT_ID && (
          <>
            <div className="staff-divider">or</div>
            <div id="google-signin-button" className="flex justify-center" />
          </>
        )}
        <p>Need access? Contact your administrator.</p>
        <Link className="staff-privacy" to="/privacy">Privacy notice</Link>
      </section>
    </main>
  );
};

export default Login;
