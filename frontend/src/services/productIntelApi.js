import api from './api';

/** Intelligent catalogue and scan-to-inventory endpoints (all same-origin /api/v2). */
export const lookupProduct = (payload) => api.post('/product-intel/lookup/', payload);
export const registerProduct = (payload) => api.post('/product-intel/register/', payload);
export const getProductIntelSettings = () => api.get('/product-intel/settings/');
export const updateProductIntelSettings = (payload) =>
  api.patch('/product-intel/settings/', payload);

export const listRegistrationBatches = (params = {}) =>
  api.get('/product-intel/batches/', { params });
export const createRegistrationBatch = (payload) =>
  api.post('/product-intel/batches/', payload);
export const getRegistrationBatch = (id) => api.get(`/product-intel/batches/${id}/`);
export const upsertRegistrationBatchItem = (id, payload) =>
  api.post(`/product-intel/batches/${id}/items/`, payload);
export const confirmRegistrationBatch = (id) =>
  api.post(`/product-intel/batches/${id}/confirm/`, {});

export const scanReceipt = (payload) => api.post('/product-intel/receiving/scan/', payload);
export const confirmReceipt = (payload) => api.post('/product-intel/receiving/confirm/', payload);

export const submitSharedCatalogEntry = (payload) =>
  api.post('/product-intel/shared/submit/', payload);
export const recognizeProductImage = (file) => {
  const body = new FormData();
  body.append('image', file);
  return api.post('/product-intel/recognize/', body, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
};

export const rowsOf = (data) => {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.results)) return data.results;
  return [];
};
