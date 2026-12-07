import Gio from 'gi://Gio';
import Gettext from 'gettext';

const domain = 'paperwm-prefs';
const localeDir = Gio.File.new_for_uri(import.meta.url).get_parent().get_child('locale');
Gettext.bindtextdomain(domain, localeDir.get_path());

export const gettext = Gettext.domain(domain).gettext;
