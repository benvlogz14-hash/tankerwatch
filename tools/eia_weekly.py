import pandas as pd,sys
N={"WCESTUS1":"crude_stock","WGTSTUS1":"gasoline_stock","WDISTUS1":"diesel_stock","WCRIMUS2":"imports","WCREXUS2":"exports","WCRFPUS2":"production","WCRRIUS2":"refining","WRPUPUS2":"use","W_EPC0_SAX_YCUOK_MBBL":"cushing_stock"}
o={}
for k,v in N.items():
    d=pd.read_excel(k+".xls",sheet_name="Data 1",header=None); print(k,'|',d.iloc[2,1]); d=d.iloc[3:,:2].dropna(); s=pd.Series(d[1].astype(float).values,pd.to_datetime(d[0]).dt.normalize()); s=s[~s.index.duplicated()]
    print('   ',s.index[0].date(),s.index[-1].date(),len(s),'last',s.iloc[-1],'weekdays',s.index.dayofweek.value_counts().to_dict(),'max gap',s.index.to_series().diff().dt.days.max()); o[v]=s
pd.DataFrame(o).rename_axis("Date").to_csv(sys.argv[1])
