import { Button as ButtonPrimitive } from "@base-ui/react/button"
import { cva, type VariantProps } from "class-variance-authority"
import { cn } from "cn"

const buttonVariants = cva(
  "group/button inline-flex shrink-0 items-center justify-center rounded-md border border-transparent bg-clip-padding text-sm font-medium whitespace-nowrap transition-[background-color,color,box-shadow,border-color,scale] duration-150 ease-out-strong not-disabled:active:scale-[0.97] not-disabled:active:duration-75 outline-none select-none focus-visible:ring-2 focus-visible:ring-ring/60 focus-visible:ring-offset-1 focus-visible:ring-offset-background disabled:cursor-default disabled:opacity-45 aria-invalid:border-destructive aria-invalid:ring-2 aria-invalid:ring-destructive/25 [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        // The one loud button on a screen: gold core, bright rim, inner glow.
        default:
          "border-(--cta-border) bg-(--cta-bg) text-(--cta-fg) shadow-cta [text-shadow:0_1px_0_rgb(0_0_0/0.18)] not-disabled:hover:bg-(--cta-bg-hover) not-disabled:active:shadow-[inset_0_0_12px_2px_var(--cta-glow)]",
        outline:
          "border-control-border bg-control text-foreground shadow-control not-disabled:hover:bg-control-hover aria-expanded:bg-control-hover",
        secondary:
          "bg-muted text-foreground not-disabled:hover:bg-accent aria-expanded:bg-accent",
        ghost:
          "text-muted-foreground not-disabled:hover:bg-control-hover not-disabled:hover:text-foreground aria-expanded:bg-control-hover aria-expanded:text-foreground",
        destructive:
          "border-hot/35 bg-hot/12 text-hot not-disabled:hover:bg-hot/18 focus-visible:ring-hot/40",
        link: "text-foreground underline decoration-faint underline-offset-4 not-disabled:hover:decoration-foreground",
      },
      size: {
        default:
          "h-8 gap-1.5 px-3 has-data-[icon=inline-end]:pr-2.5 has-data-[icon=inline-start]:pl-2.5",
        xs: "h-6 gap-1 rounded-[5px] px-2 text-xs has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 [&_svg:not([class*='size-'])]:size-3",
        sm: "h-7 gap-1.5 px-2.5 text-sm has-data-[icon=inline-end]:pr-2 has-data-[icon=inline-start]:pl-2 [&_svg:not([class*='size-'])]:size-3.5",
        lg: "h-9 gap-2 px-3.5 has-data-[icon=inline-end]:pr-3 has-data-[icon=inline-start]:pl-3",
        icon: "size-8",
        "icon-xs": "size-6 rounded-[5px] [&_svg:not([class*='size-'])]:size-3.5",
        "icon-sm": "size-7 [&_svg:not([class*='size-'])]:size-3.5",
        "icon-lg": "size-9",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Button({
  className,
  variant = "default",
  size = "default",
  ...props
}: ButtonPrimitive.Props & VariantProps<typeof buttonVariants>) {
  return (
    <ButtonPrimitive
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
}

export { Button, buttonVariants }
