import type { Page } from "@playwright/test";

/**
 * GEOTWIN_SOFTWARE_3D=1 is for computers without a graphics card, such as GitHub's. They draw about one frame
 * per second, so every wait is longer and the lightest quality level is used. What is checked stays the same.
 */
export const software = process.env.GEOTWIN_SOFTWARE_3D === "1";
export const slow = software ? 5 : 1;

export const lighten = async (page: Page) => {
  if (!software) return;
  await page.addInitScript(() => {
    if (!localStorage.getItem("geotwin.display")) localStorage.setItem("geotwin.display", JSON.stringify({ quality: "performance" }));
  });
};
