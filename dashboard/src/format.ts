const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});
const calendarDate = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeZone: "UTC",
});

export function money(dollars: number) {
  return usd.format(dollars);
}

export function date(value: string) {
  return calendarDate.format(new Date(value));
}

export function words(value: string) {
  return value.replaceAll("_", " ");
}
