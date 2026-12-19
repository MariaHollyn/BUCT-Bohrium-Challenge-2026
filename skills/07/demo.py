def make_figure():
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(3.35,2.56),layout='constrained')
    ax.plot([0,1,2],[1,3,2],marker='o',color='#215B79')
    ax.set(xlabel='Time (s)',ylabel='Signal (mV)')
    return fig
