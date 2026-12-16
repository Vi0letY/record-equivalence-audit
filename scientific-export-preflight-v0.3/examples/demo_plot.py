from matplotlib.figure import Figure

def make_figure():
    fig=Figure()
    ax=fig.add_axes([0.24,0.24,0.66,0.61])
    ax.plot([0,1,2],[0,1,0.5],color="#234A83",linewidth=1)
    ax.set_xticks([0,1,2])
    ax.set_yticks([0,1])
    ax.set_xlabel("Time",fontsize=7)
    ax.set_ylabel("Signal",fontsize=7)
    ax.set_title("Synthetic data",fontsize=8)
    return fig
