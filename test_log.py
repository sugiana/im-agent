import sys
from logging import getLogger
from pyramid.paster import setup_logging


conf_file = sys.argv[1]
setup_logging(conf_file)

log = getLogger()
log.info('Halo')
log.debug('Aman')
log.error('Ada masalah')
