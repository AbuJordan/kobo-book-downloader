from datetime import datetime

from kobodl.globals import Globals


def debug_data(*args):
    if Globals.Debug:
        log_path = (
            Globals.Settings.GetLogFilePath()
            if Globals.Settings is not None
            else './debug.log'
        )
        with open(log_path, 'a', encoding='utf-8') as debuglog:
            debuglog.write(str(datetime.now()))
            debuglog.write('\n')
            for stringable in args:
                debuglog.write(str(stringable))
                debuglog.write('\n')
