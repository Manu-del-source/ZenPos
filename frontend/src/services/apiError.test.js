import { expect, it } from 'vitest';
import { apiError } from './api';

it('never displays raw HTML or plaintext server tracebacks', () => {
  expect(apiError({ response: { status: 400, data: 'DisallowedHost: internal settings and traceback' } }))
    .toBe('The server returned HTTP 400.');
  expect(apiError({ response: { status: 502, data: '<html>upstream debug information</html>' } }))
    .toBe('The server could not complete the request. Please try again or contact your administrator.');
  expect(apiError({ response: { status: 500, data: { detail: 'private server details' } } }))
    .not.toContain('private server details');
});

it('preserves structured client errors and network feedback', () => {
  expect(apiError({ response: { status: 401, data: { detail: 'Invalid credentials.' } } }))
    .toBe('Invalid credentials.');
  expect(apiError({ response: { status: 400, data: { username: ['This field is required.'] } } }))
    .toBe('This field is required.');
  expect(apiError({ message: 'Network Error' })).toBe('The server could not be reached.');
});
