from IPython.terminal.embed import InteractiveShellEmbed
from IPython.utils.capture import capture_output
import logging

logger = logging.getLogger(__name__)

# This is a hack because nothing else worked
_display_figure = """
from IPython.display import Image, display
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import io
def display_figure(fig: Figure):
    png_buffer = io.BytesIO()
    try:
        fig.savefig(png_buffer, format='png', bbox_inches='tight', dpi=96) # Adjust dpi if needed
        png_buffer.seek(0)
        png_data = png_buffer.getvalue()

        # Create an IPython Image object from the bytes
        img = Image(data=png_data)

        # Explicitly display THIS Image object
        display(img)

    except Exception as e:
        print(f"Error during rendering/display: {e}")
    finally:
        # Clean up the figure and buffer
        plt.close(fig)
        png_buffer.close()
"""

class PlotCapturingShell(InteractiveShellEmbed):
    def __init__(self):

        super().__init__(
            colors="NoColor",  # Avoid terminal colors interfering with stdio
            user_ns={},  # Start with an empty namespace
            banner1="",  # No banner
            banner2="",  # No banner
            display_banner=False,  # No banner
            exit_msg="",  # No exit message
            term_title=False,  # No terminal title
            simple_prompt=False,  # Use simple prompt
        )
        self._pre_run()

    def _pre_run(self):
        try:
            with capture_output() as _:
                init_result = self.run_cell(_display_figure, store_history=False)
            if init_result.success:
                import matplotlib
                logger.info("Pre-run import successful.")
                logger.info(f"Current Matplotlib backend: {matplotlib.get_backend()}") 
            else:
                logger.warning(f"WARNING: Pre-run import failed: {init_result.error_in_exec}")

        except Exception as e:
            logger.error(f"Error during shell initialization or pre-run: {e}")

