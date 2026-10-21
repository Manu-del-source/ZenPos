/**
 * Complete the login handshake before allowing the app to use the session.
 * Clearing first prevents stale credentials from being attached to the login
 * request; clearing on failure prevents a half-created session from surviving.
 */
export const loginAndLoadProfile = async ({
  api,
  username,
  password,
  storage,
  clearSession,
}) => {
  clearSession();

  try {
    const { data } = await api.post('/auth/login/', {
      username: username.trim(),
      password,
    });

    if (!data?.access || !data?.refresh) {
      throw new Error('The server response did not include valid access and refresh tokens.');
    }

    storage.setItem('token', data.access);
    storage.setItem('refreshToken', data.refresh);

    const profile = await api.get('/auth/me/');
    storage.setItem('user', JSON.stringify(profile.data));
    return profile.data;
  } catch (error) {
    clearSession();
    throw error;
  }
};
