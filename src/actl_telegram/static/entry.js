// What the plugin adds to the web page: one page, under the plugins.

export function register(sdk) {
  sdk.points.contribute('core.pages', {
    id: 'telegram',
    title: 'Telegram',
    icon: 'plug',
    route: '/app/x/telegram',
    section: 'plugins',
    load: () => import('./page.js').then((module) => module.createPage(sdk)),
  });
}
