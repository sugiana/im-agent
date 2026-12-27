from datetime import date
from calendar import (
    different_locale,
    day_name,
    day_abbr,
    )


const_tgl = date(1945, 8, 17)  # Jumat Legi
const_pasaran = 1
pasaran_list = (
    ('', None),
    ('Legi', 5),
    ('Pahing', 9),
    ('Pon', 7),
    ('Wage', 4),
    ('Kliwon', 8))

# Sesuai weekday() dimana Senin = 0, Selasa = 1, dst
nilai_hari_list = (4, 3, 7, 8, 6, 9, 5)


def get_day_name(day_no, locale='id_ID.utf8', short=False):
    with different_locale(locale):
        if short:
            return day_abbr[day_no]
        return day_name[day_no]


def sisa(dibagi, pembagi):
    s = dibagi % pembagi
    if s < 0:
        return pembagi - ((-dibagi) % pembagi)
    return s


class Weton:
    def __init__(self, tgl):
        self.tgl = tgl
        pid = self.get_pasaran_id()
        self.nama_pasaran, self.nilai_pasaran = pasaran_list[pid]
        self.nama_hari, self.nilai_hari = self.get_hari()
        self.nilai_weton = self.nilai_hari + self.nilai_pasaran

    def get_pasaran_id(self):
        jeda = self.tgl - const_tgl
        jeda = jeda.days
        s = sisa(jeda, 5)
        return s + const_pasaran

    def get_hari(self):
        hari_id = self.tgl.weekday()
        nama_hari = get_day_name(hari_id)
        return nama_hari, nilai_hari_list[hari_id]


if __name__ == '__main__':
    import sys
    from datetime import datetime

    tgl_list = [
        date(1945, 8, 17),
        date(1928, 10, 28),
        date.today(),
        ]
    if sys.argv[1:]:
        tgl = datetime.strptime(sys.argv[1], '%d-%m-%Y')
        tgl_list.append(tgl.date())
    for tgl in tgl_list:
        w = Weton(tgl)
        s = '{} {} {} {} {} = {}'.format(
                tgl, w.nama_hari, w.nilai_hari, w.nama_pasaran,
                w.nilai_pasaran, w.nilai_weton)
        print(s)
