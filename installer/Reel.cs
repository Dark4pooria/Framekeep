// The film barcode: a whole film squeezed into stripes, one per moment. The same film as in ui/app.js.
// It goes dark when the work starts and gains its colour as the work is done.
using System;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace FramekeepSetup
{
    class Reel : FrameworkElement
    {
        /// <summary>How much of the film is in colour, from 0 to 1.</summary>
        public static readonly DependencyProperty ShownProperty = DependencyProperty.Register("Shown", typeof(double), typeof(Reel),
            new FrameworkPropertyMetadata(1.0, FrameworkPropertyMetadataOptions.AffectsRender));
        /// <summary>How visible the playhead is, from 0 to 1.</summary>
        public static readonly DependencyProperty HeadProperty = DependencyProperty.Register("Head", typeof(double), typeof(Reel),
            new FrameworkPropertyMetadata(0.0, FrameworkPropertyMetadataOptions.AffectsRender));

        // Each scene: its length, then its shots as the colours at the top, middle and bottom of the frame.
        static readonly object[][] Film =
        {
            new object[] { 4, new[] { 0x080808, 0x0d0d0e, 0x080808 } },
            new object[] { 34, new[] { 0x26315f, 0x8b5a80, 0x2a2433 }, new[] { 0x3b4a86, 0xd98a7c, 0x40303c } },
            new object[] { 26, new[] { 0x8fb4cf, 0xd8cfae, 0x9a7440 }, new[] { 0xa9c6d6, 0xe6c98c, 0x7c5a35 } },
            new object[] { 30, new[] { 0x2c4a3a, 0x3f6b45, 0x1c2a1d }, new[] { 0x7f9f7a, 0x35563c, 0x1a2a20 } },
            new object[] { 24, new[] { 0x3a2415, 0xb06f2d, 0x2a1a10 }, new[] { 0x1d130d, 0xe0a04c, 0x3b2414 } },
            new object[] { 32, new[] { 0x1c2b45, 0x17506b, 0x0b1c2c }, new[] { 0x76b8c4, 0x1f7f93, 0x0e3d52 } },
            new object[] { 22, new[] { 0x0c0f1d, 0x7a2455, 0x10101c }, new[] { 0x0b1226, 0x1f8a96, 0x0b0d18 } },
            new object[] { 28, new[] { 0xc9d3dc, 0xe8eaec, 0x9aa9b8 }, new[] { 0xaebccb, 0xdfe5ea, 0x76889c } },
            new object[] { 20, new[] { 0x3a0f0c, 0xd4502a, 0x240a08 }, new[] { 0x2a0d0a, 0xf0a03a, 0x5a1a10 } },
            new object[] { 27, new[] { 0x5c6f9b, 0xe6a58a, 0x4a3b50 }, new[] { 0xf0c9a0, 0xc56b6f, 0x3a2c42 } },
            new object[] { 8, new[] { 0x060606, 0x151515, 0x060606 } },
        };

        const int Rows = 128;
        BitmapSource colour, dark;
        long seed;

        double Random() { seed = seed * 16807 % 2147483647; return seed / 2147483647.0; } // the same film every time

        void Draw(int width, int stripe)
        {
            int[] bright = new int[width * Rows], dim = new int[width * Rows];
            seed = 7;
            double total = 0, sofar = 0;
            foreach (var scene in Film) total += (int)scene[0];
            int x = 0;
            foreach (var scene in Film)
            {
                sofar += (int)scene[0];
                var shot = (int[])scene[1];
                double light = 0;
                for (; x < sofar / total * width; x += stripe)
                {
                    if (Random() < 0.16)
                    {
                        shot = (int[])scene[1 + (int)(Random() * (scene.Length - 1))];
                        light = Random() * 0.3 - 0.15;
                    }
                    double middle = 0.35 + Random() * 0.3, glow = light + Random() * 0.14 - 0.07;
                    for (int y = 0; y < Rows; y++)
                    {
                        double at = (y + 0.5) / Rows, t = at < middle ? at / middle : (at - middle) / (1 - middle), grey = 0;
                        int from = shot[at < middle ? 0 : 1], to = shot[at < middle ? 1 : 2], pixel = 0;
                        for (int shift = 16; shift >= 0; shift -= 8)
                        {
                            double c = (from >> shift & 255) * (1 - t) + (to >> shift & 255) * t;
                            c = glow > 0 ? c + (255 - c) * glow : c * (1 + glow * 1.6);
                            pixel |= (int)c << shift;
                            grey += c * (shift == 16 ? 0.21 : shift == 8 ? 0.72 : 0.07);
                        }
                        int g = (int)(16 + grey * 0.2);
                        for (int i = x; i < Math.Min(x + stripe, width); i++)
                        {
                            bright[y * width + i] = pixel;
                            dim[y * width + i] = g << 16 | g << 8 | g;
                        }
                    }
                }
            }
            colour = BitmapSource.Create(width, Rows, 96, 96, PixelFormats.Bgr32, null, bright, width * 4);
            dark = BitmapSource.Create(width, Rows, 96, 96, PixelFormats.Bgr32, null, dim, width * 4);
        }

        protected override void OnRender(DrawingContext screen)
        {
            double scale = PresentationSource.FromVisual(this).CompositionTarget.TransformToDevice.M11;
            int width = (int)Math.Ceiling(ActualWidth * scale);
            if (width < 1) return;
            if (colour == null || colour.PixelWidth != width) Draw(width, Math.Max(2, (int)Math.Round(3 * scale)));
            var all = new Rect(0, 0, ActualWidth, ActualHeight);
            double head = (double)GetValue(HeadProperty), edge = ActualWidth * (double)GetValue(ShownProperty);
            screen.DrawImage(dark, all);
            screen.PushClip(new RectangleGeometry(new Rect(0, 0, edge, ActualHeight)));
            screen.DrawImage(colour, all);
            screen.Pop();
            if (head <= 0) return;
            var clear = Color.FromArgb(0, 255, 255, 255);
            var light = new LinearGradientBrush(new GradientStopCollection
                { new GradientStop(clear, 0), new GradientStop(Color.FromArgb(90, 255, 255, 255), 0.5), new GradientStop(clear, 1) }, 0);
            screen.PushOpacity(head);
            screen.PushClip(new RectangleGeometry(all));
            screen.DrawRectangle(light, null, new Rect(edge - 22, 0, 44, ActualHeight));
            screen.DrawRectangle(Brushes.White, null, new Rect(Math.Min(Math.Max(edge - 1.5, 0), ActualWidth - 3), 0, 3, ActualHeight));
            screen.Pop();
            screen.Pop();
        }
    }
}
