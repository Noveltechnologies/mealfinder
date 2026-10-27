import { expect, type APIRequestContext, type Browser, type Page } from "@playwright/test";

// Needs the real API (local/test env, console SMS provider) for the dev OTP lookup.
export const API_URL = process.env.E2E_API_URL;

export function randomPhone(): string {
  return `+9198${Math.floor(10_000_000 + Math.random() * 89_999_999)}`;
}

export async function signIn(page: Page, phone: string): Promise<void> {
  await page.getByLabel("Mobile number").fill(phone);
  await page.getByRole("button", { name: "Send code" }).click();
  await expect(page.getByText(`We sent a code to ${phone}`)).toBeVisible();

  const response = await page.request.get(`${API_URL}/api/v1/auth/_dev/last-otp`, {
    params: { phone },
  });
  expect(response.ok()).toBeTruthy();
  const { code } = (await response.json()) as { code: string };

  await page.getByLabel("Code").fill(code);
  await page.getByRole("button", { name: "Verify" }).click();
}

/** Give an account a role through the dev-only API, so a test can act as an admin. */
export async function grantRole(page: Page, phone: string, role: string): Promise<void> {
  const response = await page.request.post(`${API_URL}/api/v1/auth/_dev/grant-role`, {
    data: { phone, role },
  });
  expect(response.ok()).toBeTruthy();
}

/** Sign in through the API alone (no browser page) and return a bearer header. */
export async function apiSignIn(
  request: APIRequestContext,
  phone: string,
): Promise<Record<string, string>> {
  await request.post(`${API_URL}/api/v1/auth/otp/request`, { data: { phone } });
  const otp = await request.get(`${API_URL}/api/v1/auth/_dev/last-otp`, { params: { phone } });
  const { code } = (await otp.json()) as { code: string };
  const verified = await request.post(`${API_URL}/api/v1/auth/otp/verify`, {
    data: { phone, code },
  });
  expect(verified.ok()).toBeTruthy();
  const { access_token } = (await verified.json()) as { access_token: string };
  return { Authorization: `Bearer ${access_token}` };
}

/**
 * A signed-in, approved cook in a new browser context: applies and adds an address through
 * the UI, then an admin approves them through the API.
 */
export async function approvedCook(browser: Browser, kitchen: string): Promise<Page> {
  const cook = await (await browser.newContext()).newPage();
  await cook.goto("/login?next=%2Fbecome-a-cook");
  await signIn(cook, randomPhone());
  await cook.getByLabel("Kitchen name").fill(kitchen);
  await cook.getByRole("button", { name: "Apply" }).click();
  await expect(cook.getByTestId("approval-status")).toHaveText("pending");

  const address = cook.getByRole("form", { name: "Home address" });
  await address.getByLabel("Address line 1").fill("12 Temple Street");
  await address.getByLabel("City").fill("Hyderabad");
  await address.getByLabel("Pincode").fill("500001");
  await address.getByLabel("Latitude").fill("17.385");
  await address.getByLabel("Longitude").fill("78.4867");
  await address.getByRole("button", { name: "Save address" }).click();
  await expect(address.getByRole("status")).toHaveText("Address saved");

  const adminPhone = randomPhone();
  await grantRole(cook, adminPhone, "admin");
  // The admin gets a context of its own: signing in sets a refresh cookie, which in the
  // cook's context would replace the cook's session with the admin's.
  const adminContext = await browser.newContext();
  const admin = await apiSignIn(adminContext.request, adminPhone);
  const pending = await adminContext.request.get(`${API_URL}/api/v1/admin/cooks`, {
    params: { status: "pending" },
    headers: admin,
  });
  const cooks = (await pending.json()) as { id: string; display_name: string }[];
  const cookId = cooks.find((c) => c.display_name === kitchen)?.id;
  expect(cookId).toBeTruthy();
  const approved = await adminContext.request.post(
    `${API_URL}/api/v1/admin/cooks/${cookId}/approve`,
    { headers: admin },
  );
  expect(approved.ok()).toBeTruthy();
  await adminContext.close();

  await cook.reload();
  await expect(cook.getByTestId("approval-status")).toHaveText("approved");
  return cook;
}
