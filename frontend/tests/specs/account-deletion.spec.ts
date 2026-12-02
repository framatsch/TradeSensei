/*
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU Affero General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU Affero General Public License for more details.
 *
 * You should have received a copy of the GNU Affero General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

/**
 * Account self-deletion — Danger zone in Settings → General.
 *
 * Registers a throwaway local user through the API (never the shared E2E user),
 * deletes the account through the UI and verifies the post-deletion landing
 * and that the old credentials no longer work. Runs unauthenticated so the
 * shared storageState is not involved.
 */

import { randomUUID } from 'node:crypto';
import { test, expect } from '@playwright/test';

const API_URL = process.env.E2E_API_URL ?? 'http://localhost:8000';

test.use({ storageState: { cookies: [], origins: [] } });

test('TC-DEL-001 local user deletes their account via the Danger zone', async ({ page, request }) => {
  const username = `e2e_del_${randomUUID().replaceAll('-', '').slice(0, 12)}`;
  const password = 'E2eDeleteMe123!';

  const register = await request.post(`${API_URL}/api/v1/auth/register`, {
    data: { username, email: `${username}@example.com`, password },
  });
  expect(register.ok(), await register.text()).toBeTruthy();

  await page.goto('/login');
  await page.getByLabel('Username or Email').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  await expect(page).toHaveURL(/\/dashboard/, { timeout: 15_000 });

  await page.goto('/dashboard/settings?tab=general');
  await expect(page.getByRole('heading', { name: 'Danger zone' })).toBeVisible();
  await page.getByRole('button', { name: 'Delete my account' }).click();

  const dialog = page.getByRole('dialog', { name: 'Delete your account?' });
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole('button', { name: 'Permanently delete account' });
  await expect(confirm).toBeDisabled();

  // A wrong password keeps the user signed in and the dialog open.
  await dialog.getByLabel('Current password').fill('definitely-wrong');
  await confirm.click();
  await expect(dialog.getByRole('alert')).toHaveText('Incorrect password.');
  await expect(dialog).toBeVisible();

  await dialog.getByLabel('Current password').fill(password);
  await confirm.click();

  await expect(page).toHaveURL(/\/login\?deleted=1/, { timeout: 15_000 });
  await expect(page.getByRole('status')).toHaveText('Your account has been deleted.');

  // The old credentials are rejected.
  await page.getByLabel('Username or Email').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign In' }).click();
  await expect(page.getByText(/Incorrect username or password|Login failed/)).toBeVisible({ timeout: 8_000 });
  await expect(page).toHaveURL(/\/login/);
});
