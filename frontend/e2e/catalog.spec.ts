import { expect, test, type Locator, type Page } from "@playwright/test";

import { API_URL, approvedCook } from "./support";

test.skip(!API_URL, "set E2E_API_URL to run catalog tests against a running stack");

// A 1x1 red PNG. The server re-encodes it to WebP and makes a thumbnail.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==",
  "base64",
);

/** The image actually loaded (from storage), rather than just being in the page. */
async function expectLoaded(image: Locator, timeout?: number) {
  await expect(image).toBeVisible({ timeout });
  await expect
    .poll(() => image.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth))
    .toBeGreaterThan(0);
}

async function searchFor(page: Page, text: string) {
  await page.getByRole("searchbox", { name: "Search" }).fill(text);
  await page.getByRole("button", { name: "Search" }).click();
}

test("a cook lists a meal with a photo and a customer finds it", async ({ browser }) => {
  const stamp = Date.now();
  const kitchen = `Catalog Kitchen ${stamp}`;
  const mealName = `Gongura mutton ${stamp}`;

  // The cook creates a meal and adds a photo.
  const cook = await approvedCook(browser, kitchen);
  await cook.goto("/cook/meals");
  await expect(cook.getByTestId("active-count")).toHaveText("0 of 5 active");
  await cook.getByRole("link", { name: "New meal" }).click();

  const details = cook.getByRole("form", { name: "Meal details" });
  await details.getByLabel("Name").fill(mealName);
  await details.getByLabel("Description (optional)").fill("Slow-cooked with sorrel leaves");
  await details.getByLabel("Cuisine").selectOption("andhra");
  await details.getByLabel("Diet").selectOption("non_veg");
  await details.getByLabel("Price (₹)").fill("249");
  await details.getByLabel("Mustard").check();
  await details.getByRole("button", { name: "Create meal" }).click();
  await expect(cook).toHaveURL(/\/cook\/meals\/[0-9a-f-]{36}$/);
  await expect(cook.getByRole("heading", { name: mealName })).toBeVisible();

  const photos = cook.getByRole("region", { name: "Photos" });
  await photos
    .getByLabel("Add photo")
    .setInputFiles({ name: "meal.png", mimeType: "image/png", buffer: PNG });
  // The worker re-encodes it in the background (it polls every few seconds); until then the
  // page shows it as processing.
  await expectLoaded(photos.getByRole("img", { name: "Photo 1" }), 30_000);
  await expect(photos.getByRole("list", { name: "Photos in progress" })).toHaveCount(0);

  // A file that isn't an image is refused in the browser before any upload.
  await photos
    .getByLabel("Add photo")
    .setInputFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("hi") });
  await expect(photos.getByRole("alert")).toHaveText("Choose a JPEG, PNG or WebP photo.");

  // Put it on sale.
  await cook.getByRole("link", { name: "← Your meals" }).click();
  const row = cook.getByRole("listitem", { name: mealName });
  // The switch flips once the API has answered, not on the click, so click and then wait.
  const onSale = row.getByRole("switch", { name: `On sale: ${mealName}` });
  await onSale.click();
  await expect(onSale).toBeChecked();
  await expect(cook.getByTestId("active-count")).toHaveText("1 of 5 active");
  await expect(row.getByTestId("listing-status")).toHaveText("On sale");

  // A signed-out customer finds it.
  const customer = await (await browser.newContext()).newPage();
  await customer.goto("/");
  await customer.getByRole("link", { name: "Browse meals" }).click();
  await expect(customer).toHaveURL("/meals");
  await searchFor(customer, mealName);
  const meals = customer.getByRole("list", { name: "Meals" });
  const card = meals.getByRole("link", { name: new RegExp(mealName) });
  await expect(card).toContainText(kitchen);
  await expect(card).toContainText("₹249.00");

  // Filters narrow the list.
  await customer.getByLabel("Diet").selectOption("veg");
  await expect(customer.getByText("No meals match. Try another filter.")).toBeVisible();
  await customer.getByLabel("Diet").selectOption("non_veg");
  await customer.getByLabel("Cuisine").selectOption("andhra");
  await expect(card).toBeVisible();

  // The detail page: cook name, photo, allergens, and no way to book yet.
  await card.click();
  await expect(customer.getByRole("heading", { name: mealName })).toBeVisible();
  await expect(customer.getByTestId("cook-name")).toHaveText(kitchen);
  await expect(customer.getByText("Mustard")).toBeVisible();
  await expectLoaded(customer.getByRole("img", { name: mealName }));
  await expect(customer.getByRole("article").getByRole("button")).toHaveCount(0);
  await expect(customer.getByText("Temple Street")).toHaveCount(0);

  // Paused, it disappears from the customer side.
  await onSale.click();
  await expect(onSale).not.toBeChecked();
  await expect(cook.getByTestId("active-count")).toHaveText("0 of 5 active");
  await customer.reload();
  await expect(customer.getByText("This meal isn't available right now.")).toBeVisible();
});
