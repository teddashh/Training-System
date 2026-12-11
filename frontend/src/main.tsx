import './catalogue';
import App from "./App";
import { startApplication } from './bootstrap';
import "./style.css";
void startApplication(session => <App session={session} />);
