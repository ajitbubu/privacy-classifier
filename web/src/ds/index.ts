/**
 * The Data Safeguard design system's real components (vendored bundle.js),
 * typed loosely: they are plain React components taking DOM props plus a few
 * of their own (variant, size, as). Use these, never look-alikes.
 */
import "./setup";
import "./tokens.css";
import "./bundle.css";
import "./bundle.js";

import { type ComponentType, createElement, type ReactNode } from "react";

type Props = Record<string, unknown> & { children?: ReactNode; className?: string };
type Component = ComponentType<Props>;

interface Namespace {
  __errors: { path: string; error: string }[];
  [name: string]: unknown;
}

export const NAMESPACE = "DataSafeguardPMPDesignSystem_85ce82";
const ns = (globalThis as unknown as Record<string, Namespace>)[NAMESPACE];

/** Components this app uses; tests check every one exists. */
export const USED = [
  "Badge", "Button", "Card", "Checkbox", "Dialog", "DialogContent", "DialogDescription",
  "DialogFooter", "DialogHeader", "DialogTitle", "Drawer", "DrawerBody", "DrawerDescription",
  "DrawerFooter", "DrawerHeader", "DrawerTitle", "EmptyState", "Input", "Label", "RadioGroup",
  "RadioGroupItem", "SearchField", "Select", "Separator", "Sidebar", "Skeleton", "StatCard", "Switch", "Table",
  "TableBody",
  "TableCell", "TableHead", "TableHeader", "TableRow", "TabsList", "TabsTrigger", "Textarea",
  "UserPill",
] as const;

function pick(name: (typeof USED)[number]): Component {
  return ns[name] as Component;
}

/** The demo kit's expected failure (see setup.ts); anything else is a real error. */
export const DEMO_KIT = "ui_kits/";
export const loadErrors = (): { path: string; error: string }[] =>
  ns.__errors.filter((e) => !e.path.startsWith(DEMO_KIT));
export const demoKitErrors = (): { path: string; error: string }[] =>
  ns.__errors.filter((e) => e.path.startsWith(DEMO_KIT));
export const has = (name: string): boolean => typeof ns[name] === "function";

export const Badge = pick("Badge");
export const Button = pick("Button");
export const Card = pick("Card");
export const Checkbox = pick("Checkbox");
export const Dialog = pick("Dialog");
export const DialogContent = pick("DialogContent");
export const DialogDescription = pick("DialogDescription");
export const DialogFooter = pick("DialogFooter");
export const DialogHeader = pick("DialogHeader");
export const DialogTitle = pick("DialogTitle");
export const Drawer = pick("Drawer");
export const DrawerBody = pick("DrawerBody");
export const DrawerDescription = pick("DrawerDescription");
export const DrawerFooter = pick("DrawerFooter");
export const DrawerHeader = pick("DrawerHeader");
export const DrawerTitle = pick("DrawerTitle");
export const EmptyState = pick("EmptyState");
export const Input = pick("Input");
export const Label = pick("Label");
export const RadioGroup = pick("RadioGroup");
export const RadioGroupItem = pick("RadioGroupItem");
export const SearchField = pick("SearchField");
const RawSelect = pick("Select");
/** The design system's Select puts aria-label / aria-labelledby on a plain
 *  wrapper div, so its trigger button is announced only by its value. As a
 *  group, the label is announced when focus enters it (ui design 6A). */
export const Select: Component = (props) => createElement(RawSelect, { role: "group", ...props });
export const Separator = pick("Separator");
export const Sidebar = pick("Sidebar");
export const Skeleton = pick("Skeleton");
export const StatCard = pick("StatCard");
export const Switch = pick("Switch");
export const Table = pick("Table");
export const TableBody = pick("TableBody");
export const TableCell = pick("TableCell");
export const TableHead = pick("TableHead");
export const TableHeader = pick("TableHeader");
export const TableRow = pick("TableRow");
export const TabsList = pick("TabsList");
export const TabsTrigger = pick("TabsTrigger");
export const Textarea = pick("Textarea");
export const UserPill = pick("UserPill");
