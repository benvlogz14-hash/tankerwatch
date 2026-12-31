NAME = "always short the fear fund"; WHY = "the fund rolls into dearer futures nearly every month"; HOLD = 5
import pandas as pd
def signal(P): return pd.DataFrame({"VIXY": -1.0 * (P["VIXY"].close > 0)})
